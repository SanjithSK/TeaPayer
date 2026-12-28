import io
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import segno
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.email_service import queue_email
from .billing import generate_bill_for_poll
from .models import (
    BEVERAGE_CATEGORIES,
    Bill,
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
)
from .rotation import pick_payer_for_poll


def get_included_shop_ids_for_group(group: Group) -> list[int]:
    """
    Return IDs of shops included by default for `group`:
    - All active private shops created by `group` unless toggled off in GroupHiddenShop.
    - Any active common (superadmin) shops explicitly opted into via GroupIncludedShop.
    """
    hidden_shop_ids = set(
        GroupHiddenShop.objects.filter(group=group).values_list("shop_id", flat=True)
    )
    private_ids = list(
        Shop.objects.filter(group=group, active=True)
        .exclude(id__in=hidden_shop_ids)
        .values_list("id", flat=True)
    )
    included_common_ids = list(
        Shop.objects.filter(
            group__isnull=True,
            active=True,
            included_in_groups__group=group,
        )
        .exclude(id__in=hidden_shop_ids)
        .values_list("id", flat=True)
    )
    return list(dict.fromkeys(private_ids + included_common_ids))


def get_effective_items_for_poll(poll: Poll) -> list[dict[str, Any]]:
    """
    Return active, non-hidden items visible to `poll.group`,
    filtered by `poll.shop` (if pinned) or all included shops for the group,
    plus `poll.schedule.allowed_items` if set, with group price overrides applied,
    PLUS any poll-specific items added manually during this poll.
    """
    shop_ids: list[int] = []
    skip_menu_items = False
    if poll.manual_shop_ids:
        shop_ids = [int(sid) for sid in poll.manual_shop_ids]
    elif poll.shop_id:
        if GroupHiddenShop.objects.filter(group=poll.group, shop_id=poll.shop_id).exists():
            skip_menu_items = True
        else:
            shop_ids = [poll.shop_id]
    else:
        shop_ids = get_included_shop_ids_for_group(poll.group)
        if not shop_ids:
            skip_menu_items = True

    hidden_item_ids = set(
        GroupHiddenItem.objects.filter(group=poll.group).values_list("item_id", flat=True)
    )
    price_overrides = {
        gp.item_id: gp.price
        for gp in GroupItemPrice.objects.filter(group=poll.group)
    }

    out = []
    if not skip_menu_items:
        qs = Item.objects.visible_to(poll.group).select_related("shop").filter(shop_id__in=shop_ids, active=True)
        if hidden_item_ids:
            qs = qs.exclude(id__in=hidden_item_ids)

        if poll.manual_item_ids:
            qs = qs.filter(id__in=[int(iid) for iid in poll.manual_item_ids])
        elif poll.schedule_id and poll.schedule.allowed_items.exists():
            allowed_ids = list(poll.schedule.allowed_items.values_list("id", flat=True))
            qs = qs.filter(id__in=allowed_ids)

        for item in qs.order_by("shop__name", "name", "id"):
            eff_price = price_overrides.get(item.id, item.price)
            out.append(
                {
                    "id": item.id,
                    "name": item.name,
                    "shop_name": item.shop.name,
                    "category": item.get_category_display(),
                    "category_code": item.category,
                    "has_sugar_option": item.category in BEVERAGE_CATEGORIES,
                    "price": str(eff_price),
                    "common_price": str(item.price),
                    "is_overridden": item.id in price_overrides,
                    "is_common": item.group_id is None,
                    "is_poll_specific": False,
                }
            )

    # Always append poll-specific items added manually by any member during this poll
    extra_qs = (
        Item.objects.filter(poll=poll, active=True, is_deleted=False)
        .select_related("shop")
        .order_by("id")
    )
    for item in extra_qs:
        out.append(
            {
                "id": item.id,
                "name": item.name,
                "shop_name": item.shop.name,
                "category": item.get_category_display(),
                "category_code": item.category,
                "has_sugar_option": item.category in BEVERAGE_CATEGORIES,
                "price": str(item.price),
                "common_price": str(item.price),
                "is_overridden": False,
                "is_common": False,
                "is_poll_specific": True,
            }
        )
    return out


def should_create_poll_for_schedule(schedule: PollSchedule, target_date) -> bool:
    if not schedule.active or not schedule.group.is_active:
        return False
    if target_date.weekday() not in schedule.weekday_set:
        return False
    if GroupHoliday.objects.filter(
        Q(schedule__isnull=True) | Q(schedule=schedule),
        group=schedule.group,
        date=target_date,
    ).exists():
        return False
    return True


def broadcast_poll_ws(poll: Poll, pick: PayerPick | None = None, event_name: str = "") -> None:
    """Broadcast live poll state or payer-picked spinner event to all connected group members."""
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        layer = get_channel_layer()
        if not layer:
            return
        state = build_poll_state(poll)
        ws_group = f"tea_group_{poll.group.code.upper()}"
        if pick is not None:
            async_to_sync(layer.group_send)(
                ws_group,
                {
                    "type": "broadcast_payer_picked",
                    "poll_id": poll.id,
                    "event": event_name or "payer_picked",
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
            async_to_sync(layer.group_send)(
                ws_group,
                {"type": "broadcast_poll_state", "poll_id": poll.id, "state": state},
            )
    except Exception:
        pass


def create_poll_for_schedule(schedule: PollSchedule, target_date=None) -> tuple[Poll | None, bool]:
    """Idempotently create a Poll for `(schedule, target_date)` and pick its payer immediately."""
    tz = timezone.get_current_timezone()
    if target_date is None:
        target_date = timezone.localdate()

    existing = Poll.objects.filter(schedule=schedule, date=target_date).first()
    if existing:
        if existing.deleted_at is not None:
            return None, False
        return existing, False

    if not should_create_poll_for_schedule(schedule, target_date):
        return None, False

    opens_at = timezone.make_aware(datetime.combine(target_date, schedule.open_time), tz)
    dur_mins = max(15, min(240, int(schedule.auto_close_minutes or 60)))
    closes_at = opens_at + timedelta(minutes=dur_mins)

    shop = schedule.default_shop or schedule.group.default_shop

    with transaction.atomic():
        poll, created = Poll.objects.get_or_create(
            schedule=schedule,
            date=target_date,
            defaults={
                "group": schedule.group,
                "shop": shop,
                "status": Poll.Status.OPEN,
                "opens_at": opens_at,
                "closes_at": closes_at,
                "auto_close_at": closes_at,
            },
        )
    if created and poll:
        pick = pick_payer_for_poll(poll)
        broadcast_poll_ws(poll, pick=pick, event_name="poll.started")
    return poll, created


def should_create_poll_for_date(group: Group, target_date) -> bool:
    if target_date.weekday() not in group.active_weekday_set:
        return False
    if GroupHoliday.objects.filter(group=group, schedule__isnull=True, date=target_date).exists():
        return False
    return True


def create_daily_poll(group: Group, target_date=None) -> tuple[Poll | None, bool]:
    """
    Create today's poll for `group`'s first active schedule (creating a default schedule
    if none exists yet). Kept for backward-compatible callers and single-schedule tests.
    """
    if target_date is None:
        target_date = timezone.localdate()

    schedule = group.schedules.filter(active=True).order_by("open_time", "id").first()
    if not schedule:
        schedule = PollSchedule.objects.create(
            group=group,
            name="Daily tea",
            active=True,
            weekdays=group.active_weekdays,
            open_time=group.poll_open_time,
            close_time=group.poll_close_time,
            default_shop=group.default_shop,
        )
    return create_poll_for_schedule(schedule, target_date=target_date)


def notify_poll_opened(poll: Poll) -> None:
    site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
    poll_url = f"{site_url}/g/{poll.group.code}/?poll={poll.id}"
    for m in poll.group.memberships.filter(active=True).select_related("user__profile"):
        profile = getattr(m.user, "profile", None)
        if profile and not profile.email_poll_opened:
            continue
        if m.user.email and not (profile and profile.is_deleted):
            queue_email(
                m.user.email,
                f"ChaiRound: {poll.display_title} ({poll.group.name}) is open!",
                f"Time for tea! {poll.display_title} for {poll.group.name} is open until {timezone.localtime(poll.closes_at):%I:%M %p}.\n\nVote here: {poll_url}",
                email_type="poll",
            )


def close_poll_and_finalize(poll: Poll) -> tuple[PayerPick | None, Bill | None]:
    with transaction.atomic():
        poll = Poll.objects.select_for_update().get(pk=poll.pk)
        if poll.status == Poll.Status.OPEN:
            poll.status = Poll.Status.CLOSED
            poll.save(update_fields=["status"])

    pick = pick_payer_for_poll(poll)
    bill = generate_bill_for_poll(poll) if pick else None

    if pick:
        payer_user = pick.member.user
        profile = getattr(payer_user, "profile", None)
        if (
            payer_user.email
            and (not profile or (profile.email_payer_picked and not profile.is_deleted))
        ):
            site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
            total_str = f"Rs.{bill.total_amount}" if bill else ""
            queue_email(
                payer_user.email,
                f"ChaiRound: You are today's payer for {poll.display_title}!",
                f"It's your round for {poll.group.name} ({poll.display_title})! Total bill: {total_str}.\n\nView bill & payments: {site_url}/g/{poll.group.code}/?poll={poll.id}",
                email_type="payer",
            )

    return pick, bill


def _format_order_entry_label(item: Item, qty: int, without_sugar_qty: int) -> str:
    is_drink = item.category in BEVERAGE_CATEGORIES
    if not is_drink or without_sugar_qty <= 0:
        return f"{item.name} × {qty}"
    if without_sugar_qty >= qty:
        return f"{item.name} × {qty} (no sugar)"
    return f"{item.name} × {qty} ({without_sugar_qty} no sugar)"


def build_order_summary(
    poll: Poll,
    active_member_ids: set[int],
    votes_by_member: dict[int, Vote],
    custom_by_member: dict[int, list] | None = None,
) -> dict[str, Any]:
    """
    Build a restaurant-friendly aggregated order summary (separate from billing/split), e.g.:
      Tea 3 (2 with sugar, 1 without sugar)
    Includes one-time custom items typed by members.
    """
    buckets: dict[str, dict[str, Any]] = {}
    people_ordering = 0
    total_items = 0
    cat_order = {
        Item.Category.TEA: 0,
        Item.Category.COFFEE: 1,
        Item.Category.BEVERAGE: 2,
        Item.Category.SNACKS: 3,
        Item.Category.OTHER: 4,
    }
    custom_by_member = custom_by_member or {}

    for mid in active_member_ids:
        v = votes_by_member.get(mid)
        entries = v.get_order_entries() if (v and not v.is_skip) else []
        citems = custom_by_member.get(mid, [])
        if not entries and not citems:
            continue
        people_ordering += 1
        for it, qty, ns_qty in entries:
            is_drink = it.category in BEVERAGE_CATEGORIES
            bkey = f"item:{it.id}"
            b = buckets.get(bkey)
            if not b:
                b = {
                    "item_id": it.id,
                    "name": it.name,
                    "category": it.category,
                    "shop_name": it.shop.name if it.shop_id else "",
                    "has_sugar_option": is_drink,
                    "is_custom": False,
                    "total_qty": 0,
                    "with_sugar_qty": 0,
                    "without_sugar_qty": 0,
                }
                buckets[bkey] = b
            b["total_qty"] += qty
            total_items += qty
            if is_drink:
                clamped_ns = max(0, min(qty, ns_qty))
                b["without_sugar_qty"] += clamped_ns
                b["with_sugar_qty"] += qty - clamped_ns

        for ci in citems:
            bkey = f"custom:{ci.name.strip().lower()}"
            b = buckets.get(bkey)
            if not b:
                b = {
                    "item_id": bkey,
                    "name": ci.name.strip(),
                    "category": Item.Category.OTHER,
                    "shop_name": "Extra item",
                    "has_sugar_option": False,
                    "is_custom": True,
                    "total_qty": 0,
                    "with_sugar_qty": 0,
                    "without_sugar_qty": 0,
                }
                buckets[bkey] = b
            b["total_qty"] += ci.quantity
            total_items += ci.quantity

    summary_items = sorted(
        buckets.values(),
        key=lambda x: (cat_order.get(x["category"], 9), x["name"].lower(), str(x["item_id"])),
    )

    lines: list[str] = []
    for row in summary_items:
        total = row["total_qty"]
        if row["has_sugar_option"]:
            ws = row["with_sugar_qty"]
            ns = row["without_sugar_qty"]
            if ws > 0 and ns > 0:
                detail = f"{ws} with sugar, {ns} without sugar"
            elif ns > 0:
                detail = f"{ns} without sugar"
            else:
                detail = f"{ws} with sugar"
            row["summary_text"] = f"{row['name']} {total} ({detail})"
        else:
            row["summary_text"] = f"{row['name']} {total}"
        lines.append(f"• {row['summary_text']}")

    header = f"{poll.display_title} — Order summary ({people_ordering} {'person' if people_ordering == 1 else 'people'}, {total_items} {'item' if total_items == 1 else 'items'}):"
    copy_text = (header + "\n" + "\n".join(lines)) if lines else ""

    return {
        "total_people": people_ordering,
        "total_items": total_items,
        "items": summary_items,
        "copy_text": copy_text,
    }


def get_poll_shop_names(poll: Poll) -> list[str]:
    """Return display names of shops active for this poll."""
    if poll.manual_shop_ids:
        return list(
            Shop.objects.filter(id__in=[int(sid) for sid in poll.manual_shop_ids])
            .order_by("name")
            .values_list("name", flat=True)
        )
    if poll.shop_id and poll.shop:
        return [poll.shop.name]
    inc_ids = get_included_shop_ids_for_group(poll.group)
    if not inc_ids:
        return []
    return list(Shop.objects.filter(id__in=inc_ids).order_by("name").values_list("name", flat=True))


def get_poll_shop_label(poll: Poll) -> str:
    names = get_poll_shop_names(poll)
    if not names:
        return "No shop selected"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]}, {names[1]}"
    return f"{len(names)} shops"


def build_poll_state(poll: Poll) -> dict[str, Any]:
    members = list(
        poll.group.memberships.filter(active=True)
        .select_related("user__profile")
        .order_by("joined_at", "id")
    )
    votes_by_member = {
        v.member_id: v
        for v in poll.votes.select_related("item__shop", "member__user__profile").prefetch_related("vote_items__item__shop")
    }
    custom_by_member: dict[int, list] = {}
    for ci in poll.custom_items.select_related("member").order_by("created_at", "id"):
        custom_by_member.setdefault(ci.member_id, []).append(ci)

    items = get_effective_items_for_poll(poll)
    item_counts: dict[int, int] = {it["id"]: 0 for it in items}
    item_with_sugar: dict[int, int] = {it["id"]: 0 for it in items}
    item_without_sugar: dict[int, int] = {it["id"]: 0 for it in items}

    member_rows = []
    voted_count = 0
    for m in members:
        v = votes_by_member.get(m.id)
        citems = custom_by_member.get(m.id, [])
        labels: list[str] = []
        if v and not v.is_skip:
            order_entries = v.get_order_entries()
            for it, q, _ns in order_entries:
                if it.id in item_counts:
                    item_counts[it.id] += q
            labels.extend(_format_order_entry_label(it, q, ns) for it, q, ns in order_entries)
        for ci in citems:
            p_txt = f"Rs.{ci.unit_price}" if ci.unit_price is not None else "price TBD"
            labels.append(f"{ci.name} × {ci.quantity} ({p_txt})")

        has_voted = (v is not None) or bool(citems)
        if has_voted:
            voted_count += 1
            if labels:
                choice_label = ", ".join(labels)
            else:
                choice_label = "Not today"
        else:
            choice_label = "Pending"
        prof = getattr(m.user, "profile", None)
        av = prof.get_avatar_payload() if prof else {}
        member_rows.append(
            {
                "id": m.id,
                "name": m.display_name,
                "has_voted": has_voted,
                "is_skip": bool(v and v.is_skip and not citems),
                "choice": choice_label,
                "is_admin": m.is_owner,
                "custom_items": [
                    {
                        "id": ci.id,
                        "name": ci.name,
                        "quantity": ci.quantity,
                        "unit_price": str(ci.unit_price) if ci.unit_price is not None else None,
                    }
                    for ci in citems
                ],
                **av,
            }
        )

    order_summary = []
    for item in items:
        item["count"] = item_counts.get(item["id"], 0)

    order_summary = build_order_summary(
        poll,
        active_member_ids={m.id for m in members},
        votes_by_member=votes_by_member,
        custom_by_member=custom_by_member,
    )

    pick_data = None
    pick = PayerPick.objects.select_related("member__user__profile").filter(poll=poll).first()
    if pick:
        pick_data = {
            "member_id": pick.member_id,
            "name": pick.member.display_name,
            "kind": pick.get_kind_display(),
            "spinner": pick.spinner_data,
        }

    shop_names = get_poll_shop_names(poll)
    shop_label = get_poll_shop_label(poll)

    started_by_name = ""
    if poll.started_by_id:
        sp = getattr(poll.started_by, "profile", None)
        started_by_name = (sp.display_name if sp and sp.display_name else poll.started_by.get_full_name() or poll.started_by.email)

    all_voted = len(members) > 0 and voted_count >= len(members)
    eff_close = poll.auto_close_at or poll.closes_at

    return {
        "poll": {
            "id": poll.id,
            "kind": poll.kind,
            "title": poll.display_title,
            "started_by_name": started_by_name,
            "counts_toward_rotation": poll.counts_toward_rotation,
            "date": poll.date.isoformat(),
            "status": poll.status,
            "shop_name": shop_label,
            "shop_names": shop_names,
            "opens_at": poll.opens_at.isoformat(),
            "closes_at": eff_close.isoformat(),
            "auto_close_at": eff_close.isoformat(),
            "all_voted": all_voted,
        },
        "items": items,
        "order_summary": order_summary,
        "members": member_rows,
        "voted_count": voted_count,
        "total_members": len(members),
        "payer_pick": pick_data,
        "order_summary": order_summary,
    }


def make_upi_link_and_qr(upi_id: str, payee_name: str, amount: Decimal, note: str) -> tuple[str, str]:
    import re
    clean_upi = (upi_id or "").strip().lower()
    if not clean_upi or "@" not in clean_upi:
        return "", ""
    # NPCI UPI Linking Spec: keep '@' unescaped in `pa`, ASCII-clean `pn`/`tn` <= 50 chars
    clean_name = re.sub(r"[^A-Za-z0-9 .\-]", "", (payee_name or "").strip())[:50] or "ChaiRound Payer"
    clean_note = re.sub(r"[^A-Za-z0-9 .\-]", "", (note or "").strip())[:50] or "ChaiRound"
    params = [
        f"pa={quote(clean_upi, safe='@._-')}",
        f"pn={quote(clean_name, safe='')}",
    ]
    amt = Decimal(str(amount)) if amount is not None else Decimal("0.00")
    if amt > 0:
        params.append(f"am={amt:.2f}")
    params.append("cu=INR")
    params.append(f"tn={quote(clean_note, safe='')}")
    upi_url = "upi://pay?" + "&".join(params)

    svg_str = ""
    try:
        qr = segno.make(upi_url, error="m")
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=4, border=2, xmldecl=False)
        svg_str = buf.getvalue().decode("utf-8")
    except Exception:
        svg_str = ""
    return upi_url, svg_str


def compute_group_ledger(group: Group) -> list[dict[str, Any]]:
    unpaid_payments = (
        Payment.objects.filter(
            bill_line__bill__group=group,
            bill_line__bill__poll__deleted_at__isnull=True,
            status__in=[Payment.Status.PENDING, Payment.Status.REQUESTED, Payment.Status.MARKED_PAID],
        )
        .select_related(
            "bill_line__member__user__profile",
            "bill_line__bill__payer__user__profile",
        )
    )
    balances: dict[tuple[int, int], dict[str, Any]] = {}
    for p in unpaid_payments:
        debtor = p.bill_line.member
        creditor = p.bill_line.bill.payer
        if debtor.id == creditor.id:
            continue
        key = (debtor.id, creditor.id)
        if key not in balances:
            balances[key] = {
                "debtor": debtor,
                "creditor": creditor,
                "amount": Decimal("0.00"),
                "count": 0,
            }
        balances[key]["amount"] += p.bill_line.amount
        balances[key]["count"] += 1

    return sorted(balances.values(), key=lambda x: x["amount"], reverse=True)
