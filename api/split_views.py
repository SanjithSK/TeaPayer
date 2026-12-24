from datetime import timedelta
from decimal import Decimal, InvalidOperation

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.services import get_or_create_profile
from core.email_service import queue_email
from core.images import delete_media_file, process_and_save_square_image
from core.utils import is_rate_limited, sanitize_text
from tea.billing import recalculate_bill_for_member
from tea.models import AuditLog, Bill, BillLine, BillLineEvent, CustomOrderItem, Membership, Payment
from tea.poll_service import make_upi_link_and_qr
from .idempotency import idempotent_endpoint
from .permissions import IsGroupMember, IsGroupOwner


def _broadcast_split(bill: Bill, event_type: str = "bill.progress", line_data: dict | None = None) -> None:
    try:
        layer = get_channel_layer()
        if not layer:
            return
        lines = list(bill.lines.select_related("payment"))
        settled = sum(1 for ln in lines if hasattr(ln, "payment") and ln.payment.status == Payment.Status.CONFIRMED)
        payload = {
            "type": "split_event",
            "event": event_type,
            "bill_id": bill.id,
            "settled_count": settled,
            "total_count": len(lines),
        }
        if line_data:
            payload["line"] = line_data
        async_to_sync(layer.group_send)(f"tea_group_{bill.group.code.upper()}", payload)
    except Exception:
        pass


def _member_avatar(member: Membership) -> dict:
    prof = get_or_create_profile(member.user)
    return prof.get_avatar_payload()


def _serialize_bill_line(
    ln: BillLine,
    viewer_member_id: int,
    is_payer: bool,
    is_owner: bool,
    custom_items: list[CustomOrderItem] | None = None,
) -> dict:
    pay = getattr(ln, "payment", None)
    status = pay.status if pay else Payment.Status.PENDING
    if status == Payment.Status.MARKED_PAID:
        status = Payment.Status.REQUESTED
    now = timezone.now()
    can_undo = False
    if status == Payment.Status.CONFIRMED and ln.member_id != ln.bill.payer_id:
        if is_owner:
            can_undo = True
        elif is_payer and pay and pay.confirmed_at and (now - pay.confirmed_at) <= timedelta(minutes=15):
            can_undo = True
    is_me = ln.member_id == viewer_member_id
    can_edit_custom = bool(
        is_payer
        or is_owner
        or (is_me and status != Payment.Status.CONFIRMED)
    )
    av = _member_avatar(ln.member)
    return {
        "id": ln.id,
        "payment_id": pay.id if pay else None,
        "member_id": ln.member_id,
        "member_name": ln.member.display_name,
        "is_you": is_me,
        "is_payer": ln.member_id == ln.bill.payer_id,
        "item_name": ln.item_name_snapshot,
        "quantity": ln.quantity,
        "amount": str(ln.amount),
        "has_unpriced_items": bool(ln.has_unpriced_items),
        "can_edit_custom": can_edit_custom,
        "custom_items": [
            {
                "id": ci.id,
                "name": ci.name,
                "quantity": ci.quantity,
                "unit_price": str(ci.unit_price) if ci.unit_price is not None else None,
            }
            for ci in (custom_items or [])
        ],
        "status": status,
        "method": pay.method if pay else "",
        "payer_note": pay.payer_note if pay else "",
        "requested_at": pay.requested_at.isoformat() if (pay and pay.requested_at) else None,
        "confirmed_at": pay.confirmed_at.isoformat() if (pay and pay.confirmed_at) else None,
        "can_undo": can_undo,
        **av,
    }


def _build_split_payload(bill: Bill, viewer_membership: Membership) -> dict:
    lines = list(
        bill.lines.select_related("member__user__profile", "payment__confirmed_by", "bill__payer__user__profile")
        .prefetch_related("events__actor__profile")
        .order_by("member__joined_at", "id")
    )
    is_payer = bill.payer_id == viewer_membership.id
    is_owner = viewer_membership.is_owner

    custom_by_member: dict[int, list[CustomOrderItem]] = {}
    for ci in CustomOrderItem.objects.filter(poll=bill.poll).order_by("created_at", "id"):
        custom_by_member.setdefault(ci.member_id, []).append(ci)

    serialized_lines = [
        _serialize_bill_line(ln, viewer_membership.id, is_payer, is_owner, custom_by_member.get(ln.member_id, []))
        for ln in lines
    ]
    settled_count = sum(1 for ln in serialized_lines if ln["status"] == Payment.Status.CONFIRMED)
    my_line = next((ln for ln in lines if ln.member_id == viewer_membership.id), None)

    upi_url, upi_qr_svg = "", ""
    if my_line and not is_payer:
        payer_prof = get_or_create_profile(bill.payer.user)
        if payer_prof.upi_id:
            upi_url, upi_qr_svg = make_upi_link_and_qr(
                payer_prof.upi_id, bill.payer.display_name, my_line.amount, f"ChaiRound {bill.group.name} {bill.poll.date}"
            )

    events = []
    for ln in lines:
        for ev in ln.events.all():
            actor_name = ""
            if ev.actor_id:
                ap = getattr(ev.actor, "profile", None)
                actor_name = (ap.display_name if ap and ap.display_name else ev.actor.get_full_name() or ev.actor.email)
            events.append(
                {
                    "id": ev.id,
                    "line_id": ln.id,
                    "member_name": ln.member.display_name,
                    "event_type": ev.event_type,
                    "actor_name": actor_name,
                    "note": ev.note,
                    "created_at": ev.created_at.isoformat(),
                }
            )
    events.sort(key=lambda e: e["created_at"], reverse=True)

    return {
        "bill": {
            "id": bill.id,
            "poll_id": bill.poll_id,
            "title": bill.poll.display_title,
            "date": bill.poll.date.isoformat(),
            "group_code": bill.group.code,
            "group_name": bill.group.name,
            **bill.group.get_image_payload(),
            "total_amount": str(bill.total_amount),
            "payer_id": bill.payer_id,
            "payer_name": bill.payer.display_name,
            **_member_avatar(bill.payer),
            "settled_count": settled_count,
            "total_count": len(lines),
            "all_settled": settled_count == len(lines) and len(lines) > 0,
        },
        "is_payer": is_payer,
        "is_owner": is_owner,
        "my_line": (
            _serialize_bill_line(
                my_line, viewer_membership.id, is_payer, is_owner, custom_by_member.get(my_line.member_id, [])
            )
            if my_line
            else None
        ),
        "upi_url": upi_url,
        "upi_qr_svg": upi_qr_svg,
        "lines": serialized_lines,
        "events": events,
    }


def _get_bill_and_member_or_404(user, bill_id: int) -> tuple[Bill, Membership]:
    bill = Bill.objects.select_related("group", "poll__schedule", "payer__user__profile").filter(id=bill_id, poll__deleted_at__isnull=True).first()
    if not bill:
        raise Http404()
    membership = Membership.objects.filter(group=bill.group, user=user, active=True).select_related("user__profile").first()
    if not membership:
        raise Http404()
    # Non-participants (unless group owner) cannot open the split
    is_participant = bill.lines.filter(member=membership).exists() or bill.payer_id == membership.id
    if not is_participant and not membership.is_owner:
        raise Http404()
    return bill, membership


@api_view(["POST", "DELETE"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def me_avatar_api(request):
    prof = get_or_create_profile(request.user)
    if request.method == "DELETE":
        delete_media_file(prof.avatar_256)
        delete_media_file(prof.avatar_96)
        prof.avatar_256 = ""
        prof.avatar_96 = ""
        prof.google_avatar_url = ""
        prof.avatar_version += 1
        prof.save(update_fields=["avatar_256", "avatar_96", "google_avatar_url", "avatar_version"])
        return Response(prof.get_avatar_payload())

    if is_rate_limited(f"avatar:{request.user.id}", limit=10, window_seconds=60):
        return Response({"code": "rate_limited", "detail": "Too many uploads. Try again in a minute.", "fields": {}}, status=429)

    f = request.FILES.get("avatar") or request.FILES.get("file")
    if not f:
        return Response({"code": "validation_error", "detail": "Please choose an image file.", "fields": {"avatar": ["Required"]}}, status=400)
    try:
        rel_256, rel_96 = process_and_save_square_image(f, "avatars")
    except ValidationError as exc:
        return Response({"code": "invalid_image", "detail": exc.messages[0], "fields": {"avatar": list(exc.messages)}}, status=400)

    old_256, old_96 = prof.avatar_256, prof.avatar_96
    prof.avatar_256 = rel_256
    prof.avatar_96 = rel_96
    prof.avatar_version += 1
    prof.save(update_fields=["avatar_256", "avatar_96", "avatar_version"])
    delete_media_file(old_256)
    delete_media_file(old_96)
    return Response(prof.get_avatar_payload())


@api_view(["POST", "DELETE"])
@permission_classes([IsAuthenticated, IsGroupOwner])
@parser_classes([MultiPartParser, FormParser, JSONParser])
def group_image_api(request, code: str):
    group = request.tea_group
    if request.method == "DELETE":
        delete_media_file(group.image_256)
        delete_media_file(group.image_96)
        group.image_256 = ""
        group.image_96 = ""
        group.image_version += 1
        group.save(update_fields=["image_256", "image_96", "image_version"])
        AuditLog.objects.create(group=group, actor=request.user, action="group_image_removed")
        return Response(group.get_image_payload())

    f = request.FILES.get("image") or request.FILES.get("file")
    if not f:
        return Response({"code": "validation_error", "detail": "Please choose an image file.", "fields": {"image": ["Required"]}}, status=400)
    try:
        rel_256, rel_96 = process_and_save_square_image(f, "groups")
    except ValidationError as exc:
        return Response({"code": "invalid_image", "detail": exc.messages[0], "fields": {"image": list(exc.messages)}}, status=400)

    old_256, old_96 = group.image_256, group.image_96
    group.image_256 = rel_256
    group.image_96 = rel_96
    group.image_version += 1
    group.save(update_fields=["image_256", "image_96", "image_version"])
    delete_media_file(old_256)
    delete_media_file(old_96)
    AuditLog.objects.create(group=group, actor=request.user, action="group_image_updated")
    return Response(group.get_image_payload())


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def bill_split_api(request, bill_id: int):
    bill, membership = _get_bill_and_member_or_404(request.user, bill_id)
    return Response(_build_split_payload(bill, membership))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def bill_line_request_paid_api(request, line_id: int):
    with transaction.atomic():
        ln = get_object_or_404(BillLine.objects.select_related("bill__group", "bill__poll", "member"), id=line_id)
        bill, membership = _get_bill_and_member_or_404(request.user, ln.bill_id)
        if ln.member_id != membership.id:
            return Response({"code": "forbidden", "detail": "You can only request payment on your own share.", "fields": {}}, status=403)
        pay, _ = Payment.objects.select_for_update().get_or_create(bill_line=ln)
        if pay.status == Payment.Status.CONFIRMED:
            return Response({"code": "already_paid", "detail": "Already confirmed as paid.", "fields": {}}, status=409)
        pay.status = Payment.Status.REQUESTED
        pay.method = sanitize_text(request.data.get("method", "UPI"), max_length=16) or "UPI"
        pay.requested_at = timezone.now()
        pay.marked_by = request.user
        pay.marked_at = timezone.now()
        pay.payer_note = ""
        pay.save()
        BillLineEvent.objects.create(bill_line=ln, event_type="requested", actor=request.user, note=pay.method)
    _broadcast_split(bill, "bill.line.updated")
    return Response(_build_split_payload(bill, membership))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def bill_line_cancel_request_api(request, line_id: int):
    with transaction.atomic():
        ln = get_object_or_404(BillLine.objects.select_related("bill__group", "bill__poll", "member"), id=line_id)
        bill, membership = _get_bill_and_member_or_404(request.user, ln.bill_id)
        if ln.member_id != membership.id:
            return Response({"code": "forbidden", "detail": "You can only cancel your own request.", "fields": {}}, status=403)
        pay = Payment.objects.select_for_update().filter(bill_line=ln).first()
        if not pay or pay.status not in (Payment.Status.REQUESTED, Payment.Status.MARKED_PAID):
            return Response({"code": "invalid_state", "detail": "No pending request to cancel.", "fields": {}}, status=409)
        pay.status = Payment.Status.PENDING
        pay.requested_at = None
        pay.save()
        BillLineEvent.objects.create(bill_line=ln, event_type="cancelled", actor=request.user)
    _broadcast_split(bill, "bill.line.updated")
    return Response(_build_split_payload(bill, membership))


def _payer_or_owner_action(request, line_id: int, target_status: str, event_type: str, require_undo_window: bool = False):
    with transaction.atomic():
        ln = get_object_or_404(BillLine.objects.select_related("bill__group", "bill__poll", "member"), id=line_id)
        bill, membership = _get_bill_and_member_or_404(request.user, ln.bill_id)
        is_payer = bill.payer_id == membership.id
        is_owner = membership.is_owner
        if not is_payer and not is_owner:
            return Response({"code": "forbidden", "detail": "Only today's payer can update this split.", "fields": {}}, status=403)

        pay, _ = Payment.objects.select_for_update().get_or_create(bill_line=ln)
        now = timezone.now()
        note = sanitize_text(request.data.get("note", "") or request.data.get("reason", ""), max_length=255)
        method = sanitize_text(request.data.get("method", "Cash"), max_length=16) or "Cash"

        if require_undo_window:
            if pay.status != Payment.Status.CONFIRMED or ln.member_id == bill.payer_id:
                return Response({"code": "invalid_state", "detail": "Nothing to undo on this row.", "fields": {}}, status=409)
            if not is_owner and (not pay.confirmed_at or (now - pay.confirmed_at) > timedelta(minutes=15)):
                return Response({"code": "undo_expired", "detail": "Undo is only allowed within 15 minutes. Ask the group owner to adjust it.", "fields": {}}, status=403)
            pay.status = Payment.Status.PENDING
            pay.confirmed_at = None
            pay.confirmed_by = None
        elif event_type == "not_received":
            pay.status = Payment.Status.PENDING
            pay.requested_at = None
            pay.payer_note = note or f"{bill.payer.display_name} says this wasn't received"
        else:
            pay.status = target_status
            pay.method = pay.method or method
            pay.confirmed_at = now
            pay.confirmed_by = request.user
            pay.marked_by = request.user
            pay.marked_at = now
            pay.payer_note = ""
            if not bill.is_locked:
                bill.is_locked = True
                bill.save(update_fields=["is_locked"])

        pay.save()
        BillLineEvent.objects.create(bill_line=ln, event_type=event_type, actor=request.user, note=note or method)
        if is_owner and not is_payer:
            AuditLog.objects.create(group=bill.group, actor=request.user, action=f"split_{event_type}_override", detail=f"line={ln.id} note={note}")

    _broadcast_split(bill, "bill.line.updated")
    return Response(_build_split_payload(bill, membership))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def bill_line_confirm_api(request, line_id: int):
    return _payer_or_owner_action(request, line_id, Payment.Status.CONFIRMED, "confirmed")


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def bill_line_mark_paid_api(request, line_id: int):
    return _payer_or_owner_action(request, line_id, Payment.Status.CONFIRMED, "marked_paid")


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def bill_line_not_received_api(request, line_id: int):
    return _payer_or_owner_action(request, line_id, Payment.Status.PENDING, "not_received")


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def bill_line_undo_api(request, line_id: int):
    return _payer_or_owner_action(request, line_id, Payment.Status.PENDING, "undone", require_undo_window=True)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def bill_mark_all_paid_api(request, bill_id: int):
    bill, membership = _get_bill_and_member_or_404(request.user, bill_id)
    if bill.payer_id != membership.id and not membership.is_owner:
        return Response({"code": "forbidden", "detail": "Only today's payer can mark all paid.", "fields": {}}, status=403)
    now = timezone.now()
    with transaction.atomic():
        for ln in bill.lines.select_related("payment"):
            pay, _ = Payment.objects.select_for_update().get_or_create(bill_line=ln)
            if pay.status != Payment.Status.CONFIRMED:
                pay.status = Payment.Status.CONFIRMED
                pay.confirmed_at = now
                pay.confirmed_by = request.user
                pay.marked_at = now
                pay.marked_by = request.user
                pay.payer_note = ""
                pay.save()
                BillLineEvent.objects.create(bill_line=ln, event_type="confirmed", actor=request.user, note="Mark all paid")
        if not bill.is_locked:
            bill.is_locked = True
            bill.save(update_fields=["is_locked"])
    _broadcast_split(bill, "bill.progress")
    return Response(_build_split_payload(bill, membership))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bill_remind_api(request, bill_id: int):
    bill, membership = _get_bill_and_member_or_404(request.user, bill_id)
    if bill.payer_id != membership.id and not membership.is_owner:
        return Response({"code": "forbidden", "detail": "Only today's payer can send reminders.", "fields": {}}, status=403)
    today = timezone.localdate()
    reminded = 0
    for ln in bill.lines.select_related("payment", "member__user__profile"):
        pay = getattr(ln, "payment", None)
        if not pay or pay.status == Payment.Status.CONFIRMED or ln.member_id == bill.payer_id:
            continue
        if pay.last_reminded_on == today:
            continue
        prof = getattr(ln.member.user, "profile", None)
        if prof and (not prof.email_bill_reminder or prof.is_deleted):
            continue
        if ln.member.user.email:
            queue_email(
                ln.member.user.email,
                f"ChaiRound Reminder: Rs.{ln.amount} due to {bill.payer.display_name}",
                f"Friendly reminder: you owe {bill.payer.display_name} Rs.{ln.amount} for {bill.poll.display_title} ({bill.group.name}).",
                email_type="reminder",
            )
            pay.last_reminded_on = today
            pay.save(update_fields=["last_reminded_on"])
            reminded += 1
    return Response({"reminded": reminded})


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsGroupMember])
def group_dues_v2_api(request, code: str):
    group = request.tea_group
    me = request.tea_membership
    unpaid = (
        Payment.objects.filter(
            bill_line__bill__group=group,
            bill_line__bill__poll__deleted_at__isnull=True,
            status__in=[Payment.Status.PENDING, Payment.Status.REQUESTED, Payment.Status.MARKED_PAID],
        )
        .select_related("bill_line__bill__poll__schedule", "bill_line__bill__payer__user__profile", "bill_line__member__user__profile")
        .order_by("-bill_line__bill__poll__date", "-id")
    )

    you_owe_rows = []
    owed_to_you_rows = []
    you_owe_total = Decimal("0.00")
    owed_to_you_total = Decimal("0.00")

    for p in unpaid:
        ln = p.bill_line
        bill = ln.bill
        if ln.member_id == bill.payer_id:
            continue
        st = Payment.Status.REQUESTED if p.status == Payment.Status.MARKED_PAID else p.status
        if ln.member_id == me.id:
            you_owe_total += ln.amount
            payer_prof = get_or_create_profile(bill.payer.user)
            upi_url, _ = ("", "")
            if payer_prof.upi_id:
                upi_url, _ = make_upi_link_and_qr(payer_prof.upi_id, bill.payer.display_name, ln.amount, f"ChaiRound {group.name}")
            you_owe_rows.append(
                {
                    "line_id": ln.id,
                    "bill_id": bill.id,
                    "date": bill.poll.date.isoformat(),
                    "title": bill.poll.display_title,
                    "payer_id": bill.payer_id,
                    "payer_name": bill.payer.display_name,
                    **payer_prof.get_avatar_payload(),
                    "amount": str(ln.amount),
                    "status": st,
                    "upi_url": upi_url,
                }
            )
        elif bill.payer_id == me.id:
            owed_to_you_total += ln.amount
            debtor_prof = get_or_create_profile(ln.member.user)
            owed_to_you_rows.append(
                {
                    "line_id": ln.id,
                    "bill_id": bill.id,
                    "date": bill.poll.date.isoformat(),
                    "title": bill.poll.display_title,
                    "debtor_id": ln.member_id,
                    "debtor_name": ln.member.display_name,
                    **debtor_prof.get_avatar_payload(),
                    "amount": str(ln.amount),
                    "status": st,
                }
            )

    net = owed_to_you_total - you_owe_total
    return Response(
        {
            "you_owe_total": str(you_owe_total),
            "owed_to_you_total": str(owed_to_you_total),
            "net_amount": str(net),
            "you_owe": you_owe_rows,
            "owed_to_you": owed_to_you_rows,
        }
    )


def _parse_optional_price(raw_val) -> tuple[Decimal | None, bool]:
    if raw_val is None or str(raw_val).strip() == "":
        return None, True
    try:
        p = Decimal(str(raw_val).strip())
    except (InvalidOperation, TypeError, ValueError):
        return None, False
    if p <= 0 or p > Decimal("10000") or p.as_tuple().exponent < -2:
        return None, False
    return p.quantize(Decimal("0.01")), True


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bill_custom_item_create_api(request, bill_id: int):
    """Any active group member can add a one-time extra item to a closed bill/split (price optional)."""
    bill = Bill.objects.select_related("group", "poll").filter(id=bill_id, poll__deleted_at__isnull=True).first()
    if not bill:
        raise Http404()
    membership = Membership.objects.filter(group=bill.group, user=request.user, active=True).select_related("user__profile").first()
    if not membership:
        raise Http404()

    name = sanitize_text(request.data.get("name", ""), max_length=80)
    if not name:
        return Response({"code": "validation_error", "detail": "Enter an item name.", "fields": {"name": ["Required."]}}, status=400)
    try:
        qty = max(1, min(5, int(request.data.get("quantity", 1) or 1)))
    except (TypeError, ValueError):
        return Response({"code": "validation_error", "detail": "Quantity must be between 1 and 5.", "fields": {}}, status=400)

    unit_price, ok = _parse_optional_price(request.data.get("price"))
    if not ok:
        return Response({"code": "validation_error", "detail": "Enter a valid price between Rs.0.01 and Rs.10000, or leave blank.", "fields": {}}, status=400)

    with transaction.atomic():
        ci = CustomOrderItem.objects.create(
            poll=bill.poll,
            member=membership,
            name=name,
            quantity=qty,
            unit_price=unit_price,
        )
        line = recalculate_bill_for_member(bill, membership)
        if line:
            p_txt = f"Rs.{unit_price}" if unit_price is not None else "price TBD"
            BillLineEvent.objects.create(
                bill_line=line,
                event_type="adjusted",
                actor=request.user,
                note=f"Added {ci.name} × {ci.quantity} ({p_txt})",
            )

    _broadcast_split(bill, event_type="bill.adjusted")
    return Response(_build_split_payload(bill, membership), status=201)


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def bill_custom_item_detail_api(request, bill_id: int, item_id: int):
    """
    Update price/name/qty or delete a custom item on a closed split.
    Allowed for: payer, group admin, or the owning member (until their line is confirmed paid).
    """
    bill = Bill.objects.select_related("group", "poll").filter(id=bill_id, poll__deleted_at__isnull=True).first()
    if not bill:
        raise Http404()
    membership = Membership.objects.filter(group=bill.group, user=request.user, active=True).select_related("user__profile").first()
    if not membership:
        raise Http404()

    ci = get_object_or_404(CustomOrderItem, id=item_id, poll=bill.poll)
    is_payer = bill.payer_id == membership.id
    is_owner = membership.is_owner
    owner_line = BillLine.objects.select_related("payment").filter(bill=bill, member_id=ci.member_id).first()
    is_confirmed = bool(owner_line and hasattr(owner_line, "payment") and owner_line.payment.status == Payment.Status.CONFIRMED)

    if not (is_payer or is_owner or (ci.member_id == membership.id and not is_confirmed)):
        return Response(
            {"code": "forbidden", "detail": "Only the payer, group admin, or the member (before paid) can update this item.", "fields": {}},
            status=403,
        )

    with transaction.atomic():
        target_member = ci.member
        if request.method == "DELETE":
            deleted_label = f"{ci.name} × {ci.quantity}"
            ci.delete()
            line = recalculate_bill_for_member(bill, target_member)
            if line:
                BillLineEvent.objects.create(
                    bill_line=line,
                    event_type="adjusted",
                    actor=request.user,
                    note=f"Removed {deleted_label}",
                )
        else:
            if "name" in request.data:
                name = sanitize_text(request.data.get("name", ""), max_length=80)
                if not name:
                    return Response({"code": "validation_error", "detail": "Enter an item name.", "fields": {}}, status=400)
                ci.name = name
            if "quantity" in request.data:
                try:
                    ci.quantity = max(1, min(5, int(request.data.get("quantity", ci.quantity))))
                except (TypeError, ValueError):
                    return Response({"code": "validation_error", "detail": "Quantity must be between 1 and 5.", "fields": {}}, status=400)
            if "price" in request.data:
                unit_price, ok = _parse_optional_price(request.data.get("price"))
                if not ok:
                    return Response({"code": "validation_error", "detail": "Enter a valid price between Rs.0.01 and Rs.10000, or leave blank.", "fields": {}}, status=400)
                ci.unit_price = unit_price
            ci.save()
            line = recalculate_bill_for_member(bill, target_member)
            if line:
                p_txt = f"Rs.{ci.unit_price}" if ci.unit_price is not None else "price TBD"
                BillLineEvent.objects.create(
                    bill_line=line,
                    event_type="adjusted",
                    actor=request.user,
                    note=f"Updated {ci.name} × {ci.quantity} ({p_txt})",
                )

    _broadcast_split(bill, event_type="bill.adjusted")
    return Response(_build_split_payload(bill, membership))
