from datetime import datetime, time, timedelta
from decimal import Decimal

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.email_service import queue_email
from core.utils import sanitize_text
from tea.models import AuditLog, Bill, Group, GroupHoliday, Item, Membership, PayerPick, Payment, Poll, PollSchedule, Shop
from tea.poll_service import (
    broadcast_poll_ws,
    build_poll_state,
    close_poll_and_finalize,
    get_included_shop_ids_for_group,
    notify_poll_opened,
)
from tea.rotation import pick_payer_for_poll, rebuild_rotation
from .idempotency import idempotent_endpoint
from .permissions import IsGroupOwner


def _broadcast_group_event(group_code: str, event_name: str, poll_id: int | None = None, message: str = "") -> None:
    try:
        layer = get_channel_layer()
        if not layer:
            return
        async_to_sync(layer.group_send)(
            f"tea_group_{group_code.upper()}",
            {
                "type": "poll_update",
                "event": event_name,
                "poll_id": poll_id,
                "message": message,
            },
        )
    except Exception:
        pass


def _midnight_cap(now_local: datetime) -> datetime:
    tz = timezone.get_current_timezone()
    next_midnight = datetime.combine(now_local.date() + timedelta(days=1), time(0, 0))
    return timezone.make_aware(next_midnight, tz) - timedelta(seconds=1)


def _compute_closes_at(duration: str) -> datetime:
    now_local = timezone.localtime(timezone.now())
    cap = _midnight_cap(now_local)
    d = str(duration or "60").lower().strip()
    mins_map = {"15": 15, "15m": 15, "30": 30, "30m": 30, "60": 60, "1h": 60, "120": 120, "2h": 120}
    mins = mins_map.get(d, 60)
    target = now_local + timedelta(minutes=mins)
    return min(target, cap)


def _get_poll_and_check_owner(user, poll_id: int, include_deleted: bool = False) -> tuple[Poll, Group, Membership]:
    qs = Poll.objects.select_related("group", "schedule")
    if not include_deleted:
        qs = qs.filter(deleted_at__isnull=True)
    poll = qs.filter(id=poll_id).first()
    if not poll:
        raise Http404()
    membership = Membership.objects.filter(group=poll.group, user=user, active=True).first()
    if not membership:
        raise Http404()
    if not membership.is_owner:
        from rest_framework.exceptions import PermissionDenied
        raise PermissionDenied("Only the group admin can do this")
    return poll, poll.group, membership


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupOwner])
@idempotent_endpoint()
def start_poll_now_api(request, code: str):
    group = request.tea_group
    now_local = timezone.localtime(timezone.now())
    today = now_local.date()

    # Limit: max 5 manual polls per group per day
    todays_manual = Poll.objects.filter(
        group=group,
        kind=Poll.Kind.MANUAL,
        date=today,
        deleted_at__isnull=True,
    ).count()
    if todays_manual >= 5:
        return Response(
            {"code": "rate_limited", "detail": "Maximum 5 spontaneous polls per group per day.", "fields": {}},
            status=429,
        )

    title = sanitize_text(request.data.get("name", ""), max_length=80) or "Tea now"
    duration = request.data.get("duration", "60")
    notify = bool(request.data.get("notify", True))
    counts_toward_rotation = bool(request.data.get("counts_toward_rotation", True))

    raw_shops = request.data.get("shops")
    has_visible_shops = Shop.objects.visible_to(group).exists()
    if isinstance(raw_shops, list):
        if len(raw_shops) == 0 and has_visible_shops:
            return Response(
                {
                    "code": "validation_error",
                    "detail": "Please select at least one shop for this poll.",
                    "fields": {"shops": ["Select at least one shop."]},
                },
                status=400,
            )
        valid_shop_ids = set(Shop.objects.visible_to(group).values_list("id", flat=True))
        manual_shop_ids = list(
            dict.fromkeys(int(s) for s in raw_shops if str(s).isdigit() and int(s) in valid_shop_ids)
        )
        if len(manual_shop_ids) == 0 and has_visible_shops:
            return Response(
                {
                    "code": "validation_error",
                    "detail": "Selected shop(s) are not available for this group.",
                    "fields": {"shops": ["Select a valid shop."]},
                },
                status=400,
            )
    else:
        manual_shop_ids = []

    raw_items = request.data.get("items")
    if isinstance(raw_items, list) and len(raw_items) > 0:
        item_qs = Item.objects.visible_to(group).filter(active=True)
        if manual_shop_ids:
            item_qs = item_qs.filter(shop_id__in=manual_shop_ids)
        valid_item_ids = set(item_qs.values_list("id", flat=True))
        manual_item_ids = list(
            dict.fromkeys(int(i) for i in raw_items if str(i).isdigit() and int(i) in valid_item_ids)
        )
        if len(manual_item_ids) == 0:
            return Response(
                {
                    "code": "validation_error",
                    "detail": "Please select at least one valid item for the chosen shop(s).",
                    "fields": {"items": ["Select at least one item."]},
                },
                status=400,
            )
    else:
        manual_item_ids = []

    single_shop_id = manual_shop_ids[0] if len(manual_shop_ids) == 1 else None
    closes_at = _compute_closes_at(duration)
    poll = Poll.objects.create(
        group=group,
        schedule=None,
        kind=Poll.Kind.MANUAL,
        title=title,
        started_by=request.user,
        counts_toward_rotation=counts_toward_rotation,
        manual_shop_ids=manual_shop_ids,
        manual_item_ids=manual_item_ids,
        date=today,
        shop_id=single_shop_id,
        status=Poll.Status.OPEN,
        opens_at=now_local,
        closes_at=closes_at,
        auto_close_at=closes_at,
    )
    AuditLog.objects.create(
        group=group,
        actor=request.user,
        action="manual_poll_started",
        detail=f"poll={poll.id} title={title} counts_toward_rotation={counts_toward_rotation}",
    )

    pick = pick_payer_for_poll(poll)

    if notify:
        try:
            notify_poll_opened(poll)
        except Exception:
            pass
    if pick:
        broadcast_poll_ws(poll, pick=pick, event_name="poll.started")
    else:
        _broadcast_group_event(group.code, "poll.started", poll.id, f"{title} started!")

    return Response(
        {
            "poll_id": poll.id,
            "poll_state": build_poll_state(poll),
            "payer_pick": {
                "member_id": pick.member_id,
                "name": pick.member.display_name,
                "kind": pick.get_kind_display(),
                "spinner": pick.spinner_data,
            } if pick else None,
        },
        status=201,
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def open_scheduled_poll_now_api(request, poll_id: int):
    poll, group, _ = _get_poll_and_check_owner(request.user, poll_id)
    if poll.status == Poll.Status.OPEN:
        return Response({"poll_state": build_poll_state(poll)})
    now_local = timezone.localtime(timezone.now())
    poll.status = Poll.Status.OPEN
    poll.opens_at = now_local
    duration = request.data.get("duration")
    dur_mins = int(duration) if duration and str(duration).isdigit() else (poll.schedule.auto_close_minutes if poll.schedule else 60)
    poll.closes_at = _compute_closes_at(str(dur_mins))
    poll.auto_close_at = poll.closes_at
    poll.save(update_fields=["status", "opens_at", "closes_at", "auto_close_at"])
    pick = PayerPick.objects.filter(poll=poll).first() or pick_payer_for_poll(poll)
    AuditLog.objects.create(group=group, actor=request.user, action="scheduled_poll_opened_now", detail=f"poll={poll.id}")
    if pick:
        broadcast_poll_ws(poll, pick=pick, event_name="poll.started")
    else:
        _broadcast_group_event(group.code, "poll.started", poll.id, f"{poll.display_title} is open!")
    return Response({"poll_state": build_poll_state(poll)})


def _poll_delete_impact(poll: Poll) -> dict:
    vote_count = poll.votes.count()
    bill = Bill.objects.filter(poll=poll).select_related("payer__user__profile").first()
    payer_name = bill.payer.display_name if bill else ""
    recorded_payments = 0
    recorded_total = Decimal("0.00")
    if bill:
        for ln in bill.lines.select_related("payment"):
            pay = getattr(ln, "payment", None)
            if pay and ln.member_id != bill.payer_id and pay.status in (Payment.Status.REQUESTED, Payment.Status.MARKED_PAID, Payment.Status.CONFIRMED):
                recorded_payments += 1
                recorded_total += ln.amount
    return {
        "vote_count": vote_count,
        "has_bill": bill is not None,
        "payer_name": payer_name,
        "recorded_payments": recorded_payments,
        "recorded_total": str(recorded_total),
        "requires_typed_delete": recorded_payments > 0,
    }


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def delete_poll_api(request, poll_id: int):
    poll, group, _ = _get_poll_and_check_owner(request.user, poll_id, include_deleted=True)
    # Idempotent: already deleted is harmless
    if poll.deleted_at is not None:
        return Response({"ok": True, "already_deleted": True})

    impact = _poll_delete_impact(poll)
    if impact["requires_typed_delete"]:
        confirm_text = str(request.data.get("confirm_text", "")).strip()
        if confirm_text != "DELETE":
            return Response(
                {
                    "code": "confirm_required",
                    "detail": "Type DELETE to confirm removing a poll with recorded payments.",
                    "fields": {"confirm_text": ["Type DELETE to confirm."]},
                },
                status=400,
            )

    reason = sanitize_text(request.data.get("reason", ""), max_length=255)
    notify = bool(request.data.get("notify", impact["has_bill"]))

    with transaction.atomic():
        Group.objects.select_for_update().get(pk=group.pk)
        poll = Poll.objects.select_for_update().get(pk=poll.pk)
        if poll.deleted_at is None:
            poll.deleted_at = timezone.now()
            poll.deleted_by = request.user
            poll.delete_reason = reason
            poll.auto_close_at = None
            poll.save(update_fields=["deleted_at", "deleted_by", "delete_reason", "auto_close_at"])
            # Always rebuild rotation when deleting any poll that counts toward turn order
            # (both OPEN and CLOSED, since payer is now picked at poll creation)
            if poll.counts_toward_rotation:
                rebuild_rotation(group)
            AuditLog.objects.create(
                group=group,
                actor=request.user,
                action="poll_deleted",
                detail=f"poll={poll.id} kind={poll.kind} reason={reason} payments={impact['recorded_payments']}",
            )

    if notify:
        site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
        for m in group.memberships.filter(active=True).select_related("user__profile"):
            if m.user.email:
                try:
                    queue_email(
                        m.user.email,
                        f"ChaiRound: {poll.display_title} was removed",
                        f"The group owner deleted {poll.display_title} ({group.name})."
                        + (f"\nReason: {reason}" if reason else "")
                        + f"\n\nView group: {site_url}/groups/{group.code}/",
                        email_type="poll",
                    )
                except Exception:
                    pass

    _broadcast_group_event(group.code, "poll.deleted", poll.id, "The owner deleted this poll")
    return Response({"ok": True, "impact": impact})


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsGroupOwner])
def deleted_polls_list_api(request, code: str):
    group = request.tea_group
    cutoff = timezone.now() - timedelta(days=30)
    polls = Poll.objects.filter(group=group, deleted_at__isnull=False, deleted_at__gte=cutoff).order_by("-deleted_at")
    return Response(
        {
            "deleted_polls": [
                {
                    "id": p.id,
                    "title": p.display_title,
                    "kind": p.kind,
                    "date": p.date.isoformat(),
                    "deleted_at": p.deleted_at.isoformat(),
                    "reason": p.delete_reason,
                }
                for p in polls
            ]
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def restore_poll_api(request, poll_id: int):
    poll, group, _ = _get_poll_and_check_owner(request.user, poll_id, include_deleted=True)
    if poll.deleted_at is None:
        return Response({"ok": True, "already_active": True})
    if poll.deleted_at < timezone.now() - timedelta(days=30):
        return Response({"code": "expired", "detail": "This poll is past the 30-day restore window.", "fields": {}}, status=410)

    with transaction.atomic():
        Group.objects.select_for_update().get(pk=group.pk)
        poll = Poll.objects.select_for_update().get(pk=poll.pk)
        poll.deleted_at = None
        poll.deleted_by = None
        poll.delete_reason = ""
        poll.save(update_fields=["deleted_at", "deleted_by", "delete_reason"])
        if poll.status == Poll.Status.OPEN and poll.closes_at <= timezone.now():
            close_poll_and_finalize(poll)
        elif poll.counts_toward_rotation and poll.status == Poll.Status.CLOSED:
            rebuild_rotation(group)
        AuditLog.objects.create(group=group, actor=request.user, action="poll_restored", detail=f"poll={poll.id}")

    _broadcast_group_event(group.code, "poll.restored", poll.id, f"{poll.display_title} restored")
    return Response({"ok": True, "poll_id": poll.id})
