import csv
import secrets
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from analytics.models import Announcement, SiteConfig
from core.email_service import queue_email
from core.utils import generate_room_code, is_rate_limited, sanitize_text
from tea.billing import generate_bill_for_poll
from tea.models import (
    AuditLog,
    BEVERAGE_CATEGORIES,
    Bill,
    BillLine,
    CatalogSuggestion,
    CustomOrderItem,
    CycleMember,
    Group,
    GroupHiddenItem,
    GroupHiddenShop,
    GroupHoliday,
    GroupIncludedShop,
    GroupItemPrice,
    Item,
    Membership,
    PayerPick,
    Payment,
    Poll,
    PollSchedule,
    Shop,
    Vote,
    VoteItem,
)
from tea.poll_service import (
    build_poll_state,
    close_poll_and_finalize,
    compute_group_ledger,
    create_poll_for_schedule,
    get_effective_items_for_poll,
    get_included_shop_ids_for_group,
    get_poll_shop_label,
    make_upi_link_and_qr,
    notify_poll_opened,
)
from tea.rotation import (
    get_or_create_active_cycle,
    mark_member_paid_offline,
    pick_payer_for_poll,
    repick_payer,
    reset_rotation,
    unmark_member_paid_offline,
)
from .idempotency import idempotent_endpoint
from .permissions import IsGroupAdmin, IsGroupMember


def _broadcast_poll(poll: Poll, pick: PayerPick | None = None) -> None:
    try:
        channel_layer = get_channel_layer()
        if not channel_layer:
            return
        state = build_poll_state(poll)
        ws_group = f"tea_group_{poll.group.code}"
        if pick is not None:
            async_to_sync(channel_layer.group_send)(
                ws_group,
                {
                    "type": "broadcast_payer_picked",
                    "state": state,
                    "pick": {
                        "member_id": pick.member_id,
                        "name": pick.member.display_name,
                        "kind": pick.get_kind_display(),
                        "spinner": pick.spinner_data,
                    },
                },
            )
        else:
            async_to_sync(channel_layer.group_send)(
                ws_group,
                {"type": "broadcast_poll_state", "state": state},
            )
    except Exception:
        pass


def _ensure_due_polls_for_groups(group_ids: list[int]) -> None:
    """Lazily open polls for active schedules within their open..close window (resilient when Celery Beat isn't running)."""
    if not group_ids:
        return
    now = timezone.localtime(timezone.now())
    today = now.date()
    now_time = now.time()
    schedules = PollSchedule.objects.filter(
        group_id__in=group_ids,
        active=True,
        group__is_active=True,
        open_time__lte=now_time,
        close_time__gt=now_time,
    ).select_related("group", "default_shop")
    for schedule in schedules:
        poll, created = create_poll_for_schedule(schedule, target_date=today)
        if created and poll:
            try:
                notify_poll_opened(poll)
            except Exception:
                pass


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def home_api_view(request):
    today = timezone.localdate()
    memberships = list(
        Membership.objects.filter(user=request.user, active=True, group__is_active=True)
        .select_related("group")
        .order_by("group__name")
    )
    group_ids = [m.group_id for m in memberships]
    _ensure_due_polls_for_groups(group_ids)
    membership_by_group = {m.group_id: m for m in memberships}

    announcements = [
        {"id": a.id, "title": a.title, "message": a.message}
        for a in Announcement.objects.filter(
            active=True, start_date__lte=today, end_date__gte=today
        ).filter(Q(target_all=True) | Q(target_groups__id__in=group_ids)).distinct()
    ]

    today_polls = (
        Poll.objects.filter(group_id__in=group_ids, date=today, deleted_at__isnull=True)
        .select_related("group", "shop", "schedule")
        .order_by("status", "opens_at")
    )
    poll_cards = []
    for poll in today_polls:
        m = membership_by_group[poll.group_id]
        my_vote = Vote.objects.filter(poll=poll, member=m).select_related("item").first()
        pick = PayerPick.objects.filter(poll=poll).select_related("member__user__profile").first()
        bill = Bill.objects.filter(poll=poll).first()
        my_line = BillLine.objects.filter(bill=bill, member=m).select_related("payment").first() if bill else None
        total_members = poll.group.memberships.filter(active=True).count()
        voted_count = poll.votes.count()
        all_settled = bool(
            bill and not bill.lines.exclude(payment__status=Payment.Status.CONFIRMED).exists()
        )
        poll_cards.append(
            {
                "poll_id": poll.id,
                "title": poll.display_title,
                "status": poll.status,
                "opens_at": poll.opens_at.isoformat(),
                "closes_at": poll.closes_at.isoformat(),
                "shop_name": get_poll_shop_label(poll),
                "group": {"code": poll.group.code, "name": poll.group.name},
                "voted_count": voted_count,
                "total_members": total_members,
                "all_settled": all_settled,
                "my_vote": (
                    {
                        "is_skip": my_vote.is_skip,
                        "item_name": (
                            ", ".join(f"{it.name} × {q}" for it, q in my_vote.get_order_items())
                            if not my_vote.is_skip
                            else None
                        ),
                        "quantity": 1 if len(my_vote.get_order_items()) > 1 else my_vote.quantity,
                    }
                    if my_vote
                    else None
                ),
                "payer": (
                    {"name": pick.member.display_name, "kind": pick.get_kind_display()}
                    if pick
                    else None
                ),
                "my_bill": (
                    {
                        "amount": str(my_line.amount),
                        "is_payer": bill.payer_id == m.id,
                        "payer_name": bill.payer.display_name,
                        "payment_status": my_line.payment.status if hasattr(my_line, "payment") else "pending",
                    }
                    if my_line and bill
                    else None
                ),
            }
        )

    from .timeline_views import compute_my_pending_dues
    groups_data = []
    for m in memberships:
        g = m.group
        latest_poll = (
            Poll.objects.filter(group=g, deleted_at__isnull=True)
            .select_related("schedule")
            .order_by("-date", "-opens_at", "-id")
            .first()
        )
        latest_pick = (
            PayerPick.objects.filter(poll=latest_poll).select_related("member__user__profile").first()
            if latest_poll
            else None
        )
        dues = compute_my_pending_dues(g, m)
        groups_data.append(
            {
                "code": g.code,
                "name": g.name,
                "role": m.role,
                "is_admin": m.is_owner,
                "member_count": g.memberships.filter(active=True).count(),
                **g.get_image_payload(),
                "pending_dues_amount": dues["total_i_owe"],
                "pending_dues_count": dues["unpaid_poll_count"],
                "latest_poll": (
                    {
                        "id": latest_poll.id,
                        "title": latest_poll.display_title,
                        "status": latest_poll.status,
                        "date": latest_poll.date.isoformat(),
                        "opens_at": latest_poll.opens_at.isoformat(),
                        "closes_at": (latest_poll.auto_close_at or latest_poll.closes_at).isoformat(),
                        "payer_name": latest_pick.member.display_name if latest_pick else "",
                    }
                    if latest_poll
                    else None
                ),
            }
        )
    return Response({"announcements": announcements, "poll_cards": poll_cards, "groups": groups_data})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
@idempotent_endpoint()
def groups_list_create_api(request):
    if request.method == "GET":
        memberships = Membership.objects.filter(
            user=request.user, active=True, group__is_active=True
        ).select_related("group")
        return Response(
            [
                {"code": m.group.code, "name": m.group.name, "role": m.role}
                for m in memberships
            ]
        )

    name = sanitize_text(request.data.get("name", ""), max_length=80)
    if len(name) < 2:
        return Response(
            {"code": "validation_error", "detail": "Group name must be at least 2 characters.", "fields": {"name": ["Must be at least 2 characters."]}},
            status=400,
        )

    weekdays_list = request.data.get("weekdays") or ["0", "1", "2", "3", "4"]
    active_weekdays = ",".join(str(w) for w in weekdays_list if str(w) in {"0", "1", "2", "3", "4", "5", "6"}) or "0,1,2,3,4"
    try:
        open_t = time.fromisoformat(request.data.get("poll_open_time", "15:15"))
        close_t = time.fromisoformat(request.data.get("poll_close_time", "15:45"))
    except ValueError:
        open_t, close_t = time(15, 15), time(15, 45)

    code = generate_room_code()
    while Group.objects.filter(code=code).exists():
        code = generate_room_code()

    with transaction.atomic():
        group = Group.objects.create(
            code=code,
            name=name,
            active_weekdays=active_weekdays,
            poll_open_time=open_t,
            poll_close_time=close_t,
            created_by=request.user,
        )
        Membership.objects.create(group=group, user=request.user, role=Membership.Role.OWNER)
        PollSchedule.objects.create(
            group=group, name="Daily tea", weekdays=active_weekdays, open_time=open_t, close_time=close_t
        )
        get_or_create_active_cycle(group)

    return Response({"code": group.code, "name": group.name}, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def join_group_api(request):
    code_input = (request.data.get("invite_code") or "").strip()
    group = Group.objects.filter(invite_code=code_input, invite_enabled=True, is_active=True).first()
    if not group:
        group = Group.objects.filter(code=code_input.upper(), invite_enabled=True, is_active=True).first()
    if not group:
        return Response({"code": "invalid_invite", "detail": "Invalid or disabled invite code.", "fields": {"invite_code": ["Invalid code."]}}, status=404)

    with transaction.atomic():
        m, created = Membership.objects.get_or_create(
            group=group, user=request.user, defaults={"role": Membership.Role.MEMBER, "active": True}
        )
        if not created and not m.active:
            m.active = True
            m.left_at = None
            m.joined_at = timezone.now()
            m.save(update_fields=["active", "left_at", "joined_at"])
        get_or_create_active_cycle(group)

    return Response({"code": group.code, "name": group.name})


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsGroupMember])
def group_today_api(request, code: str):
    group = request.tea_group
    membership = request.tea_membership
    today = timezone.localdate()
    _ensure_due_polls_for_groups([group.id])

    today_polls = list(
        Poll.objects.filter(group=group, date=today, deleted_at__isnull=True)
        .select_related("shop", "schedule")
        .order_by("opens_at", "id")
    )
    poll_id_param = request.GET.get("poll")
    poll = None
    if poll_id_param and str(poll_id_param).isdigit():
        poll = next((p for p in today_polls if p.id == int(poll_id_param)), None)
    if not poll:
        poll = next((p for p in today_polls if p.status == Poll.Status.OPEN), None) or (today_polls[-1] if today_polls else None)

    poll_state = build_poll_state(poll) if poll else None
    my_vote = Vote.objects.filter(poll=poll, member=membership).first() if poll else None
    last_order = (
        Vote.objects.filter(member=membership, is_skip=False, item__isnull=False)
        .select_related("item")
        .order_by("-updated_at")
        .first()
    )

    bill_data = None
    if poll:
        bill = Bill.objects.filter(poll=poll).select_related("payer__user__profile").first()
        if bill:
            lines = list(bill.lines.select_related("member__user__profile", "payment").order_by("member__joined_at"))
            my_line = next((ln for ln in lines if ln.member_id == membership.id), None)
            upi_url, upi_qr_svg = "", ""
            if my_line and bill.payer_id != membership.id:
                payer_prof = getattr(bill.payer.user, "profile", None)
                if payer_prof and payer_prof.upi_id:
                    upi_url, upi_qr_svg = make_upi_link_and_qr(
                        payer_prof.upi_id, bill.payer.display_name, my_line.amount, f"ChaiRound {group.name} {poll.date}"
                    )
            bill_data = {
                "id": bill.id,
                "total_amount": str(bill.total_amount),
                "is_locked": bill.is_locked,
                "payer_id": bill.payer_id,
                "payer_name": bill.payer.display_name,
                "is_payer": bill.payer_id == membership.id,
                "my_amount": str(my_line.amount) if my_line else None,
                "my_payment_id": my_line.payment.id if my_line and hasattr(my_line, "payment") else None,
                "my_payment_status": my_line.payment.status if my_line and hasattr(my_line, "payment") else None,
                "upi_url": upi_url,
                "upi_qr_svg": upi_qr_svg,
                "lines": [
                    {
                        "member_id": ln.member_id,
                        "member_name": ln.member.display_name,
                        "item_name": ln.item_name_snapshot,
                        "quantity": ln.quantity,
                        "amount": str(ln.amount),
                        "payment_id": ln.payment.id if hasattr(ln, "payment") else None,
                        "payment_status": ln.payment.status if hasattr(ln, "payment") else "pending",
                    }
                    for ln in lines
                ],
            }

    active_members_qs = group.memberships.filter(active=True).select_related("user__profile")
    admin_names = [m.display_name for m in active_members_qs if m.is_owner]
    has_shop = bool(get_included_shop_ids_for_group(group)) or bool(group.default_shop_id)
    has_items = Item.objects.visible_to(group).filter(active=True).exists()
    has_schedule = group.schedules.filter(active=True).exists()
    member_count = active_members_qs.count()

    group_payload = {
        "code": group.code,
        "name": group.name,
        "rotation_scope": group.rotation_scope,
        **group.get_image_payload(),
    }
    if membership.is_owner:
        group_payload["invite_code"] = group.invite_code

    my_custom_items = []
    if poll:
        my_custom_items = [
            {
                "id": ci.id,
                "name": ci.name,
                "quantity": ci.quantity,
                "unit_price": str(ci.unit_price) if ci.unit_price is not None else None,
            }
            for ci in CustomOrderItem.objects.filter(poll=poll, member=membership).order_by("created_at", "id")
        ]

    from .poll_mgmt_views import _poll_delete_impact
    owner_extras = {}
    if membership.is_owner:
        inc_ids = set(get_included_shop_ids_for_group(group))
        hidden_item_ids = set(
            GroupHiddenItem.objects.filter(group=group).values_list("item_id", flat=True)
        )
        price_overrides = {
            gp.item_id: gp.price
            for gp in GroupItemPrice.objects.filter(group=group)
        }
        vis_shops = list(Shop.objects.visible_to(group))
        vis_items_qs = (
            Item.objects.visible_to(group)
            .filter(shop_id__in=[s.id for s in vis_shops], active=True)
            .exclude(id__in=hidden_item_ids)
            .order_by("name", "id")
        )
        items_by_shop: dict[int, list[dict]] = {}
        for it in vis_items_qs:
            items_by_shop.setdefault(it.shop_id, []).append(
                {
                    "id": it.id,
                    "name": it.name,
                    "price": str(price_overrides.get(it.id, it.price)),
                    "shop_id": it.shop_id,
                }
            )
        owner_extras["available_shops"] = [
            {
                "id": s.id,
                "name": s.name,
                "is_common": s.is_common,
                "is_included": s.id in inc_ids,
                "item_count": len(items_by_shop.get(s.id, [])),
                "items": items_by_shop.get(s.id, []),
            }
            for s in vis_shops
        ]
        owner_extras["delete_impact"] = _poll_delete_impact(poll) if poll else None

    return Response(
        {
            "group": group_payload,
            "is_admin": membership.is_owner,
            "is_owner": membership.is_owner,
            "admin_names": admin_names,
            **owner_extras,
            "my_member_id": membership.id,
            "setup_progress": {
                "has_shop": has_shop,
                "has_items": has_items,
                "has_schedule": has_schedule,
                "has_friends": member_count > 1,
            },
            "today_polls": [{"id": p.id, "title": p.display_title, "status": p.status} for p in today_polls],
            "schedules": [{"id": s.id, "name": s.name} for s in group.schedules.filter(active=True)],
            "poll_state": poll_state,
            "my_vote": (
                {"choice": "skip" if my_vote.is_skip else str(my_vote.item_id), "quantity": my_vote.quantity}
                if my_vote
                else None
            ),
            "my_order": (
                {
                    "is_skip": my_vote.is_skip,
                    "items": [
                        {"item_id": str(vi.item_id), "quantity": vi.quantity, "sugar_option": vi.sugar_option}
                        for vi in my_vote.vote_items.all()
                    ] if my_vote.vote_items.exists() else (
                        [{"item_id": str(it.id), "quantity": q, "sugar_option": "with"} for it, q in my_vote.get_order_items()]
                    ),
                }
                if my_vote
                else None
            ),
            "my_custom_items": my_custom_items,
            "last_order": (
                {
                    "item_id": str(last_order.item_id),
                    "item_name": (
                        ", ".join(
                            f"{it.name} × {q}"
                            + (
                                " (no sugar)"
                                if it.category in BEVERAGE_CATEGORIES and ns >= q
                                else (
                                    f" ({ns} no sugar)"
                                    if it.category in BEVERAGE_CATEGORIES and ns > 0
                                    else ""
                                )
                            )
                            for it, q, ns in last_order.get_order_entries()
                        )
                        or last_order.item.name
                    ),
                    "quantity": last_order.quantity,
                    "items": [
                        {"item_id": str(it.id), "quantity": q, "without_sugar_qty": ns}
                        for it, q, ns in last_order.get_order_entries()
                    ],
                }
                if last_order and last_order.item
                else None
            ),
            "default_offline_date": (today - timedelta(days=1)).isoformat(),
            "bill": bill_data,
            "active_members": [{"id": m.id, "name": m.display_name} for m in active_members_qs],
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
@idempotent_endpoint()
def cast_vote_api(request, code: str, poll_id: int):
    group = request.tea_group
    membership = request.tea_membership
    poll = get_object_or_404(Poll, id=poll_id, group=group, status=Poll.Status.OPEN)

    if is_rate_limited(f"vote:{poll.id}:{membership.id}", limit=25, window_seconds=30):
        return Response({"code": "rate_limited", "detail": "Too many vote updates.", "fields": {}}, status=429)

    items_payload = request.data.get("items")
    choice = str(request.data.get("choice", ""))

    if choice == "skip":
        pick = PayerPick.objects.filter(poll=poll).first()
        if pick and pick.member_id == membership.id:
            return Response(
                {
                    "code": "payer_cannot_skip",
                    "detail": "You are the payer for this poll and cannot mark Not today. Ask the group admin to mark you paid offline and re-spin.",
                    "fields": {},
                },
                status=400,
            )
        vote, _ = Vote.objects.update_or_create(
            poll=poll, member=membership, defaults={"item": None, "quantity": 1, "is_skip": True}
        )
        vote.vote_items.all().delete()
    elif isinstance(items_payload, list):
        if len(items_payload) == 0:
            Vote.objects.filter(poll=poll, member=membership).delete()
        else:
            valid_ids = {it["id"] for it in get_effective_items_for_poll(poll)}
            parsed: list[tuple[Item, int, str, int]] = []
            seen_ids: set[int] = set()
            for entry in items_payload:
                try:
                    iid = int(entry.get("item_id"))
                    q = max(1, min(5, int(entry.get("quantity", 1))))
                    raw_ns = entry.get("without_sugar_qty")
                    if raw_ns is None and "sugar_option" in entry:
                        ns = q if str(entry.get("sugar_option", "with")).lower() == "without" else 0
                    else:
                        ns = max(0, min(q, int(raw_ns or 0)))
                except (TypeError, ValueError, AttributeError):
                    return Response({"code": "validation_error", "detail": "Invalid item or quantity.", "fields": {}}, status=400)
                sug = "without" if str(entry.get("sugar_option", "with")).lower() == "without" else "with"
                if iid not in valid_ids:
                    return Response({"code": "invalid_item", "detail": "Item is not available in this poll.", "fields": {}}, status=400)
                if iid not in seen_ids:
                    seen_ids.add(iid)
                    it_obj = Item.objects.get(id=iid)
                    if it_obj.category not in BEVERAGE_CATEGORIES:
                        ns = 0
                        sug = VoteItem.SugarOption.WITH
                    elif ns >= q and q > 0:
                        sug = VoteItem.SugarOption.WITHOUT
                    parsed.append((it_obj, q, sug, ns))
            first_item, first_qty, _, _ = parsed[0]
            vote, _ = Vote.objects.update_or_create(
                poll=poll,
                member=membership,
                defaults={"item": first_item, "quantity": first_qty, "is_skip": False},
            )
            vote.vote_items.all().delete()
            VoteItem.objects.bulk_create(
                [
                    VoteItem(vote=vote, item=it, quantity=q, sugar_option=sug, without_sugar_qty=ns)
                    for it, q, sug, ns in parsed
                ]
            )
    else:
        try:
            item_id = int(choice)
            qty = max(1, min(5, int(request.data.get("quantity", 1))))
            ns = max(0, min(qty, int(request.data.get("without_sugar_qty", 0) or 0)))
        except (TypeError, ValueError):
            return Response({"code": "validation_error", "detail": "Invalid item or quantity.", "fields": {}}, status=400)
        valid_ids = {it["id"] for it in get_effective_items_for_poll(poll)}
        if item_id not in valid_ids:
            return Response({"code": "invalid_item", "detail": "Item is not available in this poll.", "fields": {}}, status=400)
        item = Item.objects.get(id=item_id)
        if item.category not in BEVERAGE_CATEGORIES:
            ns = 0
        vote, _ = Vote.objects.update_or_create(
            poll=poll, member=membership, defaults={"item": item, "quantity": qty, "is_skip": False}
        )
        vote.vote_items.all().delete()
        VoteItem.objects.create(
            vote=vote,
            item=item,
            quantity=qty,
            without_sugar_qty=ns,
            sugar_option=VoteItem.SugarOption.WITHOUT if (ns >= qty and qty > 0) else VoteItem.SugarOption.WITH,
        )

    _broadcast_poll(poll)
    return Response({"poll_state": build_poll_state(poll)})


def _parse_optional_price(raw_val) -> tuple[Decimal | None, bool]:
    """Return (price_or_none, is_valid). Empty/None is valid and means TBD."""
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
@permission_classes([IsAuthenticated, IsGroupMember])
def poll_custom_item_create_api(request, code: str, poll_id: int):
    """Any group member can add a one-time off-menu item on an open poll (price optional)."""
    group = request.tea_group
    membership = request.tea_membership
    poll = get_object_or_404(Poll, id=poll_id, group=group, deleted_at__isnull=True)
    if poll.status != Poll.Status.OPEN:
        return Response(
            {"code": "poll_closed", "detail": "This poll is closed. Add extra items on the split page instead.", "fields": {}},
            status=400,
        )

    name = sanitize_text(request.data.get("name", ""), max_length=80)
    if not name:
        return Response(
            {"code": "validation_error", "detail": "Enter an item name.", "fields": {"name": ["Required."]}},
            status=400,
        )
    try:
        qty = max(1, min(5, int(request.data.get("quantity", 1) or 1)))
    except (TypeError, ValueError):
        return Response({"code": "validation_error", "detail": "Quantity must be between 1 and 5.", "fields": {}}, status=400)

    unit_price, ok = _parse_optional_price(request.data.get("price"))
    if not ok:
        return Response(
            {"code": "validation_error", "detail": "Enter a valid price between Rs.0.01 and Rs.10000, or leave blank.", "fields": {"price": ["Invalid price."]}},
            status=400,
        )

    ci = CustomOrderItem.objects.create(
        poll=poll,
        member=membership,
        name=name,
        quantity=qty,
        unit_price=unit_price,
    )
    # If member previously clicked "Not today", clear skip so they're counted as ordering
    Vote.objects.filter(poll=poll, member=membership, is_skip=True).delete()

    _broadcast_poll(poll)
    return Response(
        {
            "item": {
                "id": ci.id,
                "name": ci.name,
                "quantity": ci.quantity,
                "unit_price": str(ci.unit_price) if ci.unit_price is not None else None,
            },
            "poll_state": build_poll_state(poll),
        },
        status=201,
    )


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated, IsGroupMember])
def poll_custom_item_detail_api(request, code: str, poll_id: int, item_id: int):
    group = request.tea_group
    membership = request.tea_membership
    poll = get_object_or_404(Poll, id=poll_id, group=group, deleted_at__isnull=True)
    if poll.status != Poll.Status.OPEN:
        return Response(
            {"code": "poll_closed", "detail": "This poll is closed. Edit extra items on the split page instead.", "fields": {}},
            status=400,
        )
    ci = get_object_or_404(CustomOrderItem, id=item_id, poll=poll)
    if ci.member_id != membership.id and not membership.is_owner:
        return Response({"code": "forbidden", "detail": "You can only edit your own extra items.", "fields": {}}, status=403)

    if request.method == "DELETE":
        ci.delete()
        _broadcast_poll(poll)
        return Response({"poll_state": build_poll_state(poll)})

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
            return Response({"code": "validation_error", "detail": "Invalid price.", "fields": {}}, status=400)
        ci.unit_price = unit_price
    ci.save()
    _broadcast_poll(poll)
    return Response(
        {
            "item": {
                "id": ci.id,
                "name": ci.name,
                "quantity": ci.quantity,
                "unit_price": str(ci.unit_price) if ci.unit_price is not None else None,
            },
            "poll_state": build_poll_state(poll),
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupAdmin])
@idempotent_endpoint()
def poll_open_api(request, code: str):
    group = request.tea_group
    today = timezone.localdate()
    sched_id = request.data.get("schedule_id")
    schedule = (
        group.schedules.filter(id=int(sched_id)).first()
        if sched_id and str(sched_id).isdigit()
        else group.schedules.filter(active=True).first()
    )
    if not schedule:
        schedule = PollSchedule.objects.create(
            group=group, name="Daily tea", weekdays=group.active_weekdays,
            open_time=group.poll_open_time, close_time=group.poll_close_time, default_shop=group.default_shop
        )
    GroupHoliday.objects.filter(group=group, date=today).filter(Q(schedule__isnull=True) | Q(schedule=schedule)).delete()
    tz = timezone.get_current_timezone()
    now = timezone.localtime(timezone.now())
    close_dt = timezone.make_aware(datetime.combine(today, schedule.close_time), tz)
    if close_dt <= now:
        close_dt = now + timedelta(minutes=30)
    poll, created = Poll.objects.get_or_create(
        schedule=schedule, date=today,
        defaults={"group": group, "shop": schedule.default_shop or group.default_shop, "status": Poll.Status.OPEN, "opens_at": now, "closes_at": close_dt},
    )
    if created:
        pick = pick_payer_for_poll(poll)
        notify_poll_opened(poll)
        if pick:
            _broadcast_poll(poll, pick=pick)
    return Response({"poll_id": poll.id, "poll_state": build_poll_state(poll)})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
def poll_add_item_api(request, code: str, poll_id: int):
    """Any group member can add a poll-specific item (name + rate) that everyone can vote on."""
    group = request.tea_group
    poll = get_object_or_404(Poll, id=poll_id, group=group, deleted_at__isnull=True)
    if poll.status != Poll.Status.OPEN:
        return Response(
            {"code": "poll_closed", "detail": "This poll is already closed.", "fields": {}},
            status=400,
        )

    name = sanitize_text(request.data.get("name", ""), max_length=80)
    if not name:
        return Response(
            {"code": "validation_error", "detail": "Enter an item name.", "fields": {"name": ["Required."]}},
            status=400,
        )

    raw_price = request.data.get("price")
    try:
        price = Decimal(str(raw_price).strip())
    except (InvalidOperation, TypeError, ValueError, AttributeError):
        return Response(
            {"code": "validation_error", "detail": "Enter a valid rate (Rs.).", "fields": {"price": ["Invalid rate."]}},
            status=400,
        )
    if price <= 0 or price > Decimal("10000") or price.as_tuple().exponent < -2:
        return Response(
            {"code": "validation_error", "detail": "Rate must be between Rs.0.01 and Rs.10000.", "fields": {"price": ["Invalid rate."]}},
            status=400,
        )
    price = price.quantize(Decimal("0.01"))

    raw_cat = str(request.data.get("category", Item.Category.SNACKS)).strip().lower()
    valid_cats = {c for c, _ in Item.Category.choices}
    category = raw_cat if raw_cat in valid_cats else Item.Category.SNACKS

    # Attach to poll's shop, or first included/group shop (never leaks into menu because poll=<poll>)
    shop = poll.shop if (poll.shop_id and poll.shop.group_id == group.id) else None
    if not shop:
        shop = Shop.objects.filter(group=group, active=True, is_deleted=False).first()
    if not shop:
        shop, _ = Shop.objects.get_or_create(
            group=group,
            name="This poll items",
            defaults={"note": "One-time poll items", "active": False},
        )

    item = Item.objects.create(
        shop=shop,
        group=group,
        poll=poll,
        added_by=request.user,
        name=name,
        category=category,
        price=price,
        active=True,
    )
    _broadcast_poll(poll)
    return Response(
        {
            "item": {
                "id": item.id,
                "name": item.name,
                "category_code": item.category,
                "has_sugar_option": item.category in BEVERAGE_CATEGORIES,
                "price": str(item.price),
                "is_poll_specific": True,
            },
            "poll_state": build_poll_state(poll),
        },
        status=201,
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
@idempotent_endpoint()
def poll_close_api(request, code: str, poll_id: int):
    group = request.tea_group
    membership = request.tea_membership
    poll = get_object_or_404(Poll, id=poll_id, group=group)
    is_payer = PayerPick.objects.filter(poll=poll, member=membership).exists()
    if not membership.is_owner and not is_payer:
        return Response(
            {"code": "forbidden", "detail": "Only the group admin or today's payer can close this poll.", "fields": {}},
            status=403,
        )
    had_pick = PayerPick.objects.filter(poll=poll).exists()
    pick, _ = close_poll_and_finalize(poll)
    if pick and not had_pick:
        _broadcast_poll(poll, pick=pick)
    else:
        _broadcast_poll(poll)
    return Response({"poll_state": build_poll_state(poll)})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupAdmin])
def poll_extend_api(request, code: str, poll_id: int):
    group = request.tea_group
    poll = get_object_or_404(Poll, id=poll_id, group=group, status=Poll.Status.OPEN)
    base_close = max(poll.auto_close_at or poll.closes_at, poll.closes_at, timezone.now())
    new_close = base_close + timedelta(minutes=15)
    poll.closes_at = new_close
    poll.auto_close_at = new_close
    poll.save(update_fields=["closes_at", "auto_close_at"])
    _broadcast_poll(poll)
    return Response({"poll_state": build_poll_state(poll)})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupAdmin])
def poll_skip_api(request, code: str, poll_id: int):
    group = request.tea_group
    poll = get_object_or_404(Poll, id=poll_id, group=group)
    if poll.schedule:
        GroupHoliday.objects.get_or_create(group=group, schedule=poll.schedule, date=poll.date, defaults={"reason": "Skipped by admin", "skipped_manually": True})
    if poll.status == Poll.Status.OPEN:
        poll.status = Poll.Status.SKIPPED
        poll.save(update_fields=["status"])
    return Response({"ok": True})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupAdmin])
def poll_nudge_api(request, code: str, poll_id: int):
    group = request.tea_group
    poll = get_object_or_404(Poll, id=poll_id, group=group, status=Poll.Status.OPEN)
    if is_rate_limited(f"nudge:{poll.id}", limit=1, window_seconds=300):
        return Response({"code": "rate_limited", "detail": "You already nudged everyone recently. Please wait 5 minutes.", "fields": {}}, status=429)

    voted_ids = set(poll.votes.values_list("member_id", flat=True))
    site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
    poll_url = f"{site_url}/g/{group.code}/?poll={poll.id}"
    nudged = 0
    for m in group.memberships.filter(active=True).select_related("user__profile"):
        if m.id in voted_ids:
            continue
        prof = getattr(m.user, "profile", None)
        if prof and (not prof.email_poll_reminder or prof.is_deleted):
            continue
        if m.user.email:
            queue_email(
                m.user.email,
                f"ChaiRound: Vote for {poll.display_title} ({group.name})",
                f"Quick nudge! {poll.display_title} for {group.name} is still open.\n\nVote now: {poll_url}",
                email_type="reminder",
            )
            nudged += 1
    return Response({"nudged": nud})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupAdmin])
def poll_repick_api(request, code: str, poll_id: int):
    group = request.tea_group
    poll = get_object_or_404(Poll, id=poll_id, group=group, deleted_at__isnull=True)
    mode = request.data.get("mode", "paid_offline")
    reason = sanitize_text(request.data.get("reason", ""), max_length=200)
    raw_offline_date = (request.data.get("offline_date") or "").strip()
    offline_date = None
    if raw_offline_date:
        try:
            offline_date = date.fromisoformat(raw_offline_date)
        except ValueError:
            return Response({"code": "validation_error", "detail": "Invalid date format.", "fields": {"offline_date": ["Use YYYY-MM-DD."]}}, status=400)
    try:
        if mode == "manual":
            raw_mid = request.data.get("manual_member_id") or request.data.get("member_id") or 0
            target = get_object_or_404(Membership, id=int(raw_mid), group=group, active=True)
            bill = Bill.objects.filter(poll=poll).first()
            if bill and bill.is_locked:
                raise ValueError("Cannot change payer after a payment is confirmed.")
            if bill:
                bill.delete()
            PayerPick.objects.filter(poll=poll).delete()
            pick = pick_payer_for_poll(poll, manual_member=target, actor=request.user, reason=reason)
            if pick and poll.status == Poll.Status.CLOSED:
                generate_bill_for_poll(poll)
            AuditLog.objects.create(group=group, actor=request.user, action="manual_payer", detail=f"Payer={target.display_name}, reason={reason}")
        else:
            pick = repick_payer(poll, mode=mode, actor=request.user, reason=reason, offline_date=offline_date)
        if pick:
            _broadcast_poll(poll, pick=pick)
        return Response({"poll_state": build_poll_state(poll)})
    except ValueError as exc:
        return Response({"code": "conflict", "detail": str(exc), "fields": {}}, status=409)


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
def payment_mark_paid_api(request, code: str, payment_id: int):
    group = request.tea_group
    membership = request.tea_membership
    payment = get_object_or_404(Payment, id=payment_id, bill_line__bill__group=group, bill_line__member=membership)
    if payment.status == Payment.Status.PENDING:
        payment.status = Payment.Status.MARKED_PAID
        payment.method = str(request.data.get("method", "upi"))[:16]
        payment.marked_by = request.user
        payment.marked_at = timezone.now()
        payment.save(update_fields=["status", "method", "marked_by", "marked_at"])
        _broadcast_poll(payment.bill_line.bill.poll)
    return Response({"status": payment.status})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
@idempotent_endpoint()
def payment_confirm_api(request, code: str, payment_id: int):
    group = request.tea_group
    membership = request.tea_membership
    payment = get_object_or_404(Payment, id=payment_id, bill_line__bill__group=group)
    bill = payment.bill_line.bill
    if bill.payer_id != membership.id and not membership.is_owner:
        return Response({"code": "forbidden", "detail": "Only today's payer or a group admin can confirm.", "fields": {}}, status=403)
    payment.status = Payment.Status.CONFIRMED
    payment.marked_by = request.user
    payment.marked_at = timezone.now()
    payment.save(update_fields=["status", "marked_by", "marked_at"])
    if bill.payer_id != payment.bill_line.member_id and not bill.is_locked:
        bill.is_locked = True
        bill.save(update_fields=["is_locked"])
    _broadcast_poll(bill.poll)
    return Response({"status": payment.status})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
def payment_confirm_all_api(request, code: str, bill_id: int):
    group = request.tea_group
    membership = request.tea_membership
    bill = get_object_or_404(Bill, id=bill_id, group=group)
    if bill.payer_id != membership.id and not membership.is_owner:
        return Response({"code": "forbidden", "detail": "Only today's payer or a group admin can confirm.", "fields": {}}, status=403)
    Payment.objects.filter(bill_line__bill=bill).exclude(status=Payment.Status.CONFIRMED).update(
        status=Payment.Status.CONFIRMED, marked_by=request.user, marked_at=timezone.now()
    )
    if bill.lines.exclude(member_id=bill.payer_id).exists() and not bill.is_locked:
        bill.is_locked = True
        bill.save(update_fields=["is_locked"])
    _broadcast_poll(bill.poll)
    return Response({"ok": True})


@api_view(["POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
def payment_remind_api(request, code: str, payment_id: int):
    group = request.tea_group
    membership = request.tea_membership
    payment = get_object_or_404(Payment, id=payment_id, bill_line__bill__group=group)
    bill = payment.bill_line.bill
    if bill.payer_id != membership.id and not membership.is_owner:
        return Response({"code": "forbidden", "detail": "Only payer or admin can send reminders.", "fields": {}}, status=403)
    today = timezone.localdate()
    if payment.last_reminded_on == today:
        return Response({"code": "rate_limited", "detail": "Already reminded today.", "fields": {}}, status=429)
    debtor = payment.bill_line.member.user
    if debtor.email:
        queue_email(
            debtor.email,
            f"ChaiRound Reminder: Rs.{payment.bill_line.amount} due for {group.name}",
            f"You owe {bill.payer.display_name} Rs.{payment.bill_line.amount} for {group.name} ({bill.poll.date}).",
            email_type="reminder",
        )
        payment.last_reminded_on = today
        payment.save(update_fields=["last_reminded_on"])
    return Response({"ok": True})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
def schedules_api(request, code: str):
    group = request.tea_group
    membership = request.tea_membership
    cfg = SiteConfig.get_solo()

    if request.method == "POST":
        if not membership.is_owner:
            return Response({"code": "forbidden", "detail": "Only the group admin can do this", "fields": {}}, status=403)
        action = request.data.get("action", "create")
        if action == "create":
            if group.schedules.count() >= cfg.max_schedules_per_group:
                return Response({"code": "limit", "detail": f"Max {cfg.max_schedules_per_group} schedules.", "fields": {}}, status=400)
            name = sanitize_text(request.data.get("name", ""), max_length=60) or "Tea time"
            weekdays = ",".join(str(w) for w in (request.data.get("weekdays") or ["0", "1", "2", "3", "4"]) if str(w) in {"0", "1", "2", "3", "4", "5", "6"})
            try:
                open_t = time.fromisoformat(request.data.get("open_time", "15:15"))
            except ValueError:
                return Response({"code": "validation_error", "detail": "Invalid open time format.", "fields": {"open_time": ["Enter a valid time."]}}, status=400)
            raw_dur = request.data.get("auto_close_minutes", 60)
            try:
                auto_close_minutes = int(raw_dur)
            except (TypeError, ValueError):
                return Response({"code": "validation_error", "detail": "Duration must be a number between 15 and 240.", "fields": {"auto_close_minutes": ["Enter 15 to 240 minutes."]}}, status=400)
            if auto_close_minutes < 15 or auto_close_minutes > 240:
                return Response({"code": "validation_error", "detail": "Close automatically after must be between 15 and 240 minutes.", "fields": {"auto_close_minutes": ["Enter 15 to 240 minutes."]}}, status=400)
            close_t = (datetime.combine(date.today(), open_t) + timedelta(minutes=auto_close_minutes)).time()
            rem = max(1, min(60, int(request.data.get("reminder_minutes", 10) or 10)))
            shop_id = request.data.get("default_shop_id")
            shop = Shop.objects.visible_to(group).filter(id=int(shop_id)).first() if shop_id else group.default_shop
            sched = PollSchedule.objects.create(
                group=group,
                name=name,
                weekdays=weekdays,
                open_time=open_t,
                close_time=close_t,
                auto_close_minutes=auto_close_minutes,
                reminder_minutes=rem,
                default_shop=shop,
            )
            allowed = request.data.get("allowed_items") or []
            if allowed:
                sched.allowed_items.set(Item.objects.visible_to(group).filter(id__in=allowed))
        elif action == "toggle":
            sched = get_object_or_404(PollSchedule, id=int(request.data.get("schedule_id", 0)), group=group)
            sched.active = not sched.active
            sched.save(update_fields=["active"])
        elif action == "delete":
            get_object_or_404(PollSchedule, id=int(request.data.get("schedule_id", 0)), group=group).delete()
        elif action == "rotation_scope":
            scope = request.data.get("rotation_scope", Group.RotationScope.SHARED)
            if scope in dict(Group.RotationScope.choices):
                group.rotation_scope = scope
                group.save(update_fields=["rotation_scope"])

    return Response(
        {
            "rotation_scope": group.rotation_scope,
            "max_schedules": cfg.max_schedules_per_group,
            "schedules": [
                {
                    "id": s.id,
                    "name": s.name,
                    "active": s.active,
                    "weekdays": s.weekdays,
                    "open_time": s.open_time.strftime("%H:%M"),
                    "close_time": s.close_time.strftime("%H:%M"),
                    "auto_close_minutes": s.auto_close_minutes,
                    "reminder_minutes": s.reminder_minutes,
                    "default_shop_id": s.default_shop_id,
                    "default_shop_name": s.default_shop.name if s.default_shop else None,
                }
                for s in group.schedules.select_related("default_shop").all()
            ],
            "shops": [{"id": sh.id, "name": sh.name, "is_common": sh.is_common} for sh in Shop.objects.visible_to(group)],
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
def menu_api(request, code: str):
    group = request.tea_group
    membership = request.tea_membership
    warning = ""

    if request.method == "POST":
        if not membership.is_owner:
            return Response({"code": "forbidden", "detail": "Only the group admin can do this", "fields": {}}, status=403)
        action = request.data.get("action")

        def _parse_price(raw_val) -> Decimal | None:
            try:
                p = Decimal(str(raw_val))
            except (InvalidOperation, TypeError, ValueError):
                return None
            if p <= 0 or p > Decimal("10000") or p.as_tuple().exponent < -2:
                return None
            return p.quantize(Decimal("0.01"))

        if action == "create_shop":
            name = sanitize_text(request.data.get("name", ""), max_length=80)
            if not name:
                return Response({"code": "validation_error", "detail": "Shop name is required.", "fields": {"name": ["Required"]}}, status=400)
            force = bool(request.data.get("confirm_duplicate"))
            if not force and Shop.objects.filter(group__isnull=True, name__iexact=name, is_deleted=False).exists():
                return Response({"code": "duplicate_warning", "detail": f"'{name}' exists in Common catalog. Confirm to add anyway.", "fields": {}}, status=409)
            sh = Shop.objects.create(
                group=group,
                name=name,
                city_area=sanitize_text(request.data.get("city_area", ""), max_length=100),
                note=sanitize_text(request.data.get("note", ""), max_length=255),
            )
            AuditLog.objects.create(group=group, actor=request.user, action="shop_created", detail=sh.name)
        elif action == "edit_shop":
            sh = get_object_or_404(Shop, id=int(request.data.get("shop_id")), group=group)
            name = sanitize_text(request.data.get("name", ""), max_length=80)
            if not name:
                return Response({"code": "validation_error", "detail": "Shop name is required.", "fields": {"name": ["Required"]}}, status=400)
            sh.name = name
            sh.note = sanitize_text(request.data.get("note", ""), max_length=255)
            sh.save(update_fields=["name", "note"])
            AuditLog.objects.create(group=group, actor=request.user, action="shop_edited", detail=sh.name)
        elif action == "delete_shop":
            sh = get_object_or_404(Shop, id=int(request.data.get("shop_id")), group=group)
            sh.is_deleted = True
            sh.active = False
            sh.save(update_fields=["is_deleted", "active"])
            AuditLog.objects.create(group=group, actor=request.user, action="shop_deleted", detail=sh.name)
        elif action == "add_item":
            shop_val = request.data.get("shop_id")
            if shop_val == "__new__":
                sh = Shop.objects.create(group=group, name=sanitize_text(request.data.get("new_shop_name", ""), max_length=80))
            else:
                sh = get_object_or_404(Shop.objects.visible_to(group, include_inactive=True), id=int(shop_val))
            name = sanitize_text(request.data.get("name", ""), max_length=80)
            price = _parse_price(request.data.get("price", "0"))
            if price is None:
                return Response({"code": "validation_error", "detail": "Enter a valid price between Rs.0.01 and Rs.10000.", "fields": {"price": ["Invalid price."]}}, status=400)
            force = bool(request.data.get("confirm_duplicate"))
            if not force and Item.objects.filter(group__isnull=True, name__iexact=name, is_deleted=False).exists():
                return Response({"code": "duplicate_warning", "detail": f"'{name}' exists in Common catalog. Confirm to add anyway.", "fields": {}}, status=409)
            it = Item.objects.create(
                shop=sh, group=group, name=name,
                category=request.data.get("category", Item.Category.TEA),
                price=price,
                active=bool(request.data.get("active", True)),
            )
            AuditLog.objects.create(group=group, actor=request.user, action="item_created", detail=f"{it.name} Rs.{it.price}")
        elif action == "edit_item":
            it = get_object_or_404(Item, id=int(request.data.get("item_id")), group=group)
            name = sanitize_text(request.data.get("name", ""), max_length=80)
            price = _parse_price(request.data.get("price", it.price))
            if not name:
                return Response({"code": "validation_error", "detail": "Product name is required.", "fields": {"name": ["Required"]}}, status=400)
            if price is None:
                return Response({"code": "validation_error", "detail": "Enter a valid price between Rs.0.01 and Rs.10000.", "fields": {"price": ["Invalid price."]}}, status=400)
            it.name = name
            it.price = price
            it.category = request.data.get("category", it.category)
            it.active = bool(request.data.get("active", it.active))
            if request.data.get("shop_id"):
                it.shop = get_object_or_404(Shop.objects.visible_to(group, include_inactive=True), id=int(request.data.get("shop_id")))
            it.save()
            AuditLog.objects.create(group=group, actor=request.user, action="item_edited", detail=f"{it.name} Rs.{it.price}")
        elif action == "duplicate_item":
            src = get_object_or_404(Item, id=int(request.data.get("item_id")), group=group)
            dup = Item.objects.create(
                shop=src.shop, group=group, name=f"{src.name} (copy)"[:80],
                category=src.category, price=src.price, active=src.active,
            )
            AuditLog.objects.create(group=group, actor=request.user, action="item_duplicated", detail=dup.name)
        elif action == "update_price":
            it = get_object_or_404(Item, id=int(request.data.get("item_id")), group=group)
            price = _parse_price(request.data.get("price"))
            if price is None:
                return Response({"code": "validation_error", "detail": "Enter a valid price between Rs.0.01 and Rs.10000.", "fields": {"price": ["Invalid price."]}}, status=400)
            it.price = price
            it.save(update_fields=["price"])
            AuditLog.objects.create(group=group, actor=request.user, action="item_price_updated", detail=f"{it.name} Rs.{it.price}")
        elif action == "delete_item":
            it = get_object_or_404(Item, id=int(request.data.get("item_id")), group=group)
            if Vote.objects.filter(item=it).exists() or BillLine.objects.filter(item_name_snapshot=it.name, bill__group=group).exists():
                it.is_deleted = True
                it.active = False
                it.save(update_fields=["is_deleted", "active"])
            else:
                it.delete()
        elif action == "toggle_hide_item":
            it = get_object_or_404(Item, id=int(request.data.get("item_id")), group__isnull=True)
            obj = GroupHiddenItem.objects.filter(group=group, item=it).first()
            if obj:
                obj.delete()
            else:
                GroupHiddenItem.objects.create(group=group, item=it)
        elif action == "set_price_override":
            it = get_object_or_404(Item, id=int(request.data.get("item_id")), group__isnull=True)
            raw = str(request.data.get("price", "")).strip()
            if not raw:
                GroupItemPrice.objects.filter(group=group, item=it).delete()
            else:
                GroupItemPrice.objects.update_or_create(group=group, item=it, defaults={"price": Decimal(raw)})
        elif action == "suggest_item":
            it = get_object_or_404(Item, id=int(request.data.get("item_id")), group=group)
            CatalogSuggestion.objects.create(
                group=group, submitted_by=request.user, kind=CatalogSuggestion.Kind.ITEM,
                source_shop=it.shop, source_item=it, name=it.name, category=it.category, price=it.price,
            )
        elif action == "set_default_shop":
            raw_shop_id = request.data.get("shop_id")
            if raw_shop_id in (None, "", "null"):
                group.default_shop = None
                group.save(update_fields=["default_shop"])
            else:
                sh = get_object_or_404(Shop.objects.visible_to(group, include_inactive=True), id=int(raw_shop_id))
                group.default_shop = sh
                group.save(update_fields=["default_shop"])
                Poll.objects.filter(group=group, status=Poll.Status.OPEN, shop__isnull=True).update(shop=sh)
        elif action == "toggle_include_shop":
            sh = get_object_or_404(Shop.objects.visible_to(group, include_inactive=True), id=int(request.data.get("shop_id")))
            if sh.group_id == group.id:
                # Private shop: included by default -> toggle via GroupHiddenShop
                obj, created = GroupHiddenShop.objects.get_or_create(group=group, shop=sh)
                if not created:
                    obj.delete()
            else:
                # Common shop: excluded by default -> toggle via GroupIncludedShop
                GroupHiddenShop.objects.filter(group=group, shop=sh).delete()
                obj, created = GroupIncludedShop.objects.get_or_create(group=group, shop=sh)
                if not created:
                    obj.delete()
        elif action == "add_starter_items":
            sh = Shop.objects.filter(group=group, active=True).first()
            if not sh:
                sh = Shop.objects.create(group=group, name=f"{group.name} Tea Stall")
            starters = [
                ("Chai", Item.Category.TEA, Decimal("10.00")),
                ("Black tea", Item.Category.TEA, Decimal("12.00")),
                ("Coffee", Item.Category.COFFEE, Decimal("20.00")),
                ("Snack", Item.Category.SNACKS, Decimal("15.00")),
            ]
            for sname, scat, sprice in starters:
                if not Item.objects.filter(group=group, shop=sh, name__iexact=sname, is_deleted=False).exists():
                    Item.objects.create(shop=sh, group=group, name=sname, category=scat, price=sprice, active=True)

    hidden_items = set(GroupHiddenItem.objects.filter(group=group).values_list("item_id", flat=True))
    included_shop_ids = set(get_included_shop_ids_for_group(group))
    overrides = {gp.item_id: str(gp.price) for gp in GroupItemPrice.objects.filter(group=group)}
    shops = Shop.objects.visible_to(group, include_inactive=True)
    items = Item.objects.visible_to(group, include_inactive=True).select_related("shop")

    return Response(
        {
            "is_owner": membership.is_owner,
            "default_shop_id": group.default_shop_id,
            "shops": [
                {"id": s.id, "name": s.name, "city_area": s.city_area, "note": s.note, "is_common": s.is_common, "is_included": s.id in included_shop_ids}
                for s in shops
            ],
            "items": [
                {
                    "id": it.id,
                    "name": it.name,
                    "category": it.category,
                    "shop_id": it.shop_id,
                    "shop_name": it.shop.name,
                    "price": str(it.price),
                    "override_price": overrides.get(it.id),
                    "is_common": it.is_common,
                    "is_hidden": it.id in hidden_items,
                    "active": it.active,
                }
                for it in items
            ],
            "warning": warning,
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
def fairness_api(request, code: str):
    group = request.tea_group
    membership = request.tea_membership
    if request.method == "POST":
        if not membership.is_owner:
            return Response({"code": "forbidden", "detail": "Only the group admin can do this", "fields": {}}, status=403)
        action = request.data.get("action", "update_flags")
        if action == "reset_rotation":
            reason = sanitize_text(request.data.get("reason", ""), max_length=200)
            reset_rotation(group, actor=request.user, reason=reason)
            group.refresh_from_db(fields=["rotation_reset_at"])
        elif action == "mark_paid_offline":
            target = get_object_or_404(Membership, id=int(request.data.get("member_id", 0)), group=group, active=True)
            raw_date = (request.data.get("offline_date") or "").strip()
            off_date = None
            if raw_date:
                try:
                    off_date = date.fromisoformat(raw_date)
                except ValueError:
                    return Response({"code": "validation_error", "detail": "Invalid date format.", "fields": {"offline_date": ["Use YYYY-MM-DD."]}}, status=400)
            note = sanitize_text(request.data.get("note", ""), max_length=120)
            mark_member_paid_offline(group, target, offline_date=off_date, note=note, actor=request.user)
        elif action == "unmark_paid_offline":
            target = get_object_or_404(Membership, id=int(request.data.get("member_id", 0)), group=group, active=True)
            unmark_member_paid_offline(group, target, actor=request.user)
        else:
            target = get_object_or_404(Membership, id=int(request.data.get("member_id")), group=group)
            target.catchup_turns = max(0, int(request.data.get("catchup_turns", 0)))
            target.priority_flag = bool(request.data.get("priority_flag"))
            target.priority_flag_at = timezone.now() if target.priority_flag else None
            target.save(update_fields=["catchup_turns", "priority_flag", "priority_flag_at"])
            cycle = get_or_create_active_cycle(group)
            CycleMember.objects.filter(cycle=cycle, member=target).update(excused=bool(request.data.get("excused")))
            AuditLog.objects.create(group=group, actor=request.user, action="edit_fairness_flags", detail=target.display_name)

    cycle = get_or_create_active_cycle(group)
    entries = cycle.cycle_members.select_related("member__user__profile", "paid_poll").filter(member__active=True)
    all_time = (
        Membership.objects.filter(group=group)
        .select_related("user__profile")
        .annotate(times_paid=Count("fronted_bills", distinct=True), total_fronted=Sum("fronted_bills__total_amount"))
    )
    return Response(
        {
            "code": group.code,
            "is_owner": membership.is_owner,
            "rotation_reset_at": group.rotation_reset_at.isoformat() if group.rotation_reset_at else None,
            "default_offline_date": (timezone.localdate() - timedelta(days=1)).isoformat(),
            "cycle_number": cycle.number,
            "entries": [
                {
                    "member_id": cm.member_id,
                    "name": cm.member.display_name,
                    "is_admin": cm.member.is_owner,
                    **(cm.member.user.profile.get_avatar_payload() if hasattr(cm.member.user, "profile") else {}),
                    "paid": cm.has_paid,
                    "paid_date": (
                        cm.paid_poll.date.isoformat()
                        if cm.paid_poll
                        else (cm.paid_offline_date.isoformat() if cm.paid_offline and cm.paid_offline_date else None)
                    ),
                    "paid_offline": cm.paid_offline,
                    "paid_offline_date": cm.paid_offline_date.isoformat() if cm.paid_offline_date else None,
                    "paid_offline_note": cm.paid_offline_note,
                    "excused": cm.excused,
                    "catchup_turns": cm.member.catchup_turns,
                    "priority_flag": cm.member.priority_flag,
                }
                for cm in entries
            ],
            "all_time": [
                {"name": m.display_name, "times_paid": m.times_paid, "total_fronted": str(m.total_fronted or "0.00")}
                for m in all_time
            ],
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsGroupMember])
def unpaid_api(request, code: str):
    group = request.tea_group
    ledger = compute_group_ledger(group)
    unpaid = (
        Payment.objects.filter(bill_line__bill__group=group, status__in=[Payment.Status.PENDING, Payment.Status.MARKED_PAID])
        .select_related("bill_line__bill__poll", "bill_line__bill__payer__user__profile", "bill_line__member__user__profile")
    )
    return Response(
        {
            "ledger": [
                {"debtor": r["debtor"].display_name, "creditor": r["creditor"].display_name, "amount": str(r["amount"]), "count": r["count"]}
                for r in ledger
            ],
            "items": [
                {
                    "payment_id": p.id,
                    "date": p.bill_line.bill.poll.date.isoformat(),
                    "member_id": p.bill_line.member_id,
                    "member_name": p.bill_line.member.display_name,
                    "payer_id": p.bill_line.bill.payer_id,
                    "payer_name": p.bill_line.bill.payer.display_name,
                    "amount": str(p.bill_line.amount),
                    "status": p.status,
                    "reminded_today": p.last_reminded_on == timezone.localdate(),
                }
                for p in unpaid
            ],
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsGroupMember])
def history_api(request, code: str):
    group = request.tea_group
    me = request.tea_membership
    if request.GET.get("export") == "csv":
        if not me.is_owner:
            return Response({"code": "forbidden", "detail": "Only the group owner can export CSV.", "fields": {}}, status=403)
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = f'attachment; filename="chairound-{group.code}-bills.csv"'
        w = csv.writer(resp)
        w.writerow(["Date", "Payer", "Member", "Item", "Qty", "Amount", "Status"])
        for ln in BillLine.objects.filter(bill__group=group).select_related("bill__poll", "bill__payer__user__profile", "member__user__profile", "payment"):
            w.writerow([ln.bill.poll.date.isoformat(), ln.bill.payer.display_name, ln.member.display_name, ln.item_name_snapshot, ln.quantity, ln.amount, ln.payment.status])
        return resp

    if me.is_owner:
        bills = Bill.objects.filter(group=group, poll__deleted_at__isnull=True).select_related("poll", "payer__user__profile", "poll__payer_pick")[:50]
    else:
        bills = Bill.objects.filter(group=group, poll__deleted_at__isnull=True).filter(Q(lines__member=me) | Q(payer=me)).distinct().select_related("poll", "payer__user__profile", "poll__payer_pick")[:50]

    members = Membership.objects.filter(group=group).select_related("user__profile").annotate(
        consumed=Sum("bill_lines__amount"), fronted=Sum("fronted_bills__total_amount")
    )
    return Response(
        {
            "is_owner": me.is_owner,
            "bills": [
                {"id": b.id, "date": b.poll.date.isoformat(), "title": b.poll.display_title, "payer": b.payer.display_name, "total": str(b.total_amount)}
                for b in bills
            ],
            "member_totals": [
                {"name": m.display_name, "consumed": str(m.consumed or "0.00"), "fronted": str(m.fronted or "0.00")}
                for m in members
            ] if me.is_owner else [],
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsGroupMember])
def group_info_api(request, code: str):
    """WhatsApp-style Group info payload. Accessible to all group members; no emails or UPI IDs exposed."""
    from accounts.services import get_or_create_profile
    group = request.tea_group
    me = request.tea_membership

    members_qs = list(group.memberships.filter(active=True).select_related("user__profile"))
    # Sort: viewer first, then group admin, then alphabetical
    members_qs.sort(key=lambda m: (0 if m.id == me.id else (1 if m.is_owner else 2), m.display_name.lower()))

    creator_payload = None
    if group.created_by_id:
        cprof = get_or_create_profile(group.created_by)
        creator_payload = {
            "id": group.created_by_id,
            "name": cprof.name,
            **cprof.get_avatar_payload(),
        }

    return Response(
        {
            "code": group.code,
            "name": group.name,
            **group.get_image_payload(),
            "members_count": len(members_qs),
            "created_at": group.created_at.isoformat(),
            "created_by": creator_payload,
            "is_admin": me.is_owner,
            "invite_code": group.invite_code,
            "invite_enabled": group.invite_enabled,
            "members": [
                {
                    "id": m.id,
                    "name": m.display_name,
                    "role": "admin" if m.is_owner else "member",
                    "is_admin": m.is_owner,
                    "is_me": m.id == me.id,
                    **get_or_create_profile(m.user).get_avatar_payload(),
                }
                for m in members_qs
            ],
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated, IsGroupMember])
def group_settings_api(request, code: str):
    group = request.tea_group
    membership = request.tea_membership

    if request.method == "POST":
        action = request.data.get("action")
        if action == "leave":
            if membership.is_owner:
                return Response({"code": "owner_must_transfer", "detail": "Transfer ownership before leaving the group.", "fields": {}}, status=409)
            membership.active = False
            membership.left_at = timezone.now()
            membership.save(update_fields=["active", "left_at"])
            return Response({"left": True})
        if not membership.is_owner:
            return Response({"code": "forbidden", "detail": "Only the group admin can do this", "fields": {}}, status=403)
        if action == "regen_invite":
            group.invite_code = secrets.token_urlsafe(8)
            group.invite_enabled = True
            group.save(update_fields=["invite_code", "invite_enabled"])
            AuditLog.objects.create(group=group, actor=request.user, action="invite_regenerated")
        elif action == "toggle_invite":
            group.invite_enabled = not group.invite_enabled
            group.save(update_fields=["invite_enabled"])
            AuditLog.objects.create(group=group, actor=request.user, action="invite_toggled", detail=str(group.invite_enabled))
        elif action == "invite_email":
            em = (request.data.get("email") or "").strip().lower()
            validate_email(em)
            site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
            queue_email(em, f"Invited to {group.name} on ChaiRound", f"Join with code {group.invite_code}: {site_url}/join/{group.invite_code}/")
            AuditLog.objects.create(group=group, actor=request.user, action="invite_email_sent", detail=em)
        elif action == "transfer_ownership":
            target = get_object_or_404(Membership, id=int(request.data.get("member_id")), group=group, active=True)
            if target.id != membership.id:
                with transaction.atomic():
                    membership.role = Membership.Role.MEMBER
                    membership.save(update_fields=["role"])
                    target.role = Membership.Role.ADMIN
                    target.save(update_fields=["role"])
                    group.created_by = target.user
                    group.save(update_fields=["created_by"])
                    AuditLog.objects.create(group=group, actor=request.user, action="admin_transferred", detail=f"to={target.user_id}")
                return Response({"transferred": True})
        elif action == "delete_group":
            group.is_active = False
            group.save(update_fields=["is_active"])
            AuditLog.objects.create(group=group, actor=request.user, action="group_deleted")
            return Response({"deleted": True, "left": True})
        elif action == "remove_member":
            t = get_object_or_404(Membership, id=int(request.data.get("member_id")), group=group, active=True)
            if t.id != membership.id:
                t.active = False
                t.left_at = timezone.now()
                t.save(update_fields=["active", "left_at"])
                AuditLog.objects.create(group=group, actor=request.user, action="member_removed", detail=f"member={t.id}")
        elif action == "reset_rotation":
            reason = sanitize_text(request.data.get("reason", ""), max_length=200)
            reset_rotation(group, actor=request.user, reason=reason)
            group.refresh_from_db(fields=["rotation_reset_at"])

    from accounts.services import get_or_create_profile
    resp_data = {
        "code": group.code,
        "name": group.name,
        "is_owner": membership.is_owner,
        "rotation_reset_at": group.rotation_reset_at.isoformat() if group.rotation_reset_at else None,
        **group.get_image_payload(),
        "invite_enabled": group.invite_enabled,
        "members": [
            {
                "id": m.id,
                "name": m.display_name,
                "role": "admin" if m.is_owner else "member",
                "is_admin": m.is_owner,
                "is_owner": m.is_owner,
                "is_me": m.id == membership.id,
                **get_or_create_profile(m.user).get_avatar_payload(),
            }
            for m in group.memberships.filter(active=True).select_related("user__profile")
        ],
    }
    if membership.is_owner:
        resp_data["invite_code"] = group.invite_code
    return Response(resp_data)
