import io
from datetime import datetime
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import segno
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.email_service import queue_email
from .billing import generate_bill_for_poll
from .models import (
    Bill,
    Group,
    GroupHoliday,
    Membership,
    PayerPick,
    Payment,
    Poll,
    Vote,
)
from .rotation import pick_payer_for_poll


def should_create_poll_for_date(group: Group, target_date) -> bool:
    if target_date.weekday() not in group.active_weekday_set:
        return False
    if GroupHoliday.objects.filter(group=group, date=target_date).exists():
        return False
    return True


def create_daily_poll(group: Group, target_date=None) -> tuple[Poll | None, bool]:
    """
    Idempotently create today's poll for `group` if it is an active day and not a holiday.
    Returns (poll, created).
    """
    tz = timezone.get_current_timezone()
    if target_date is None:
        target_date = timezone.localdate()

    existing = Poll.objects.filter(group=group, date=target_date).first()
    if existing:
        return existing, False

    if not should_create_poll_for_date(group, target_date):
        return None, False

    opens_at = timezone.make_aware(datetime.combine(target_date, group.poll_open_time), tz)
    closes_at = timezone.make_aware(datetime.combine(target_date, group.poll_close_time), tz)
    if closes_at <= opens_at:
        closes_at = opens_at + timezone.timedelta(minutes=30)

    with transaction.atomic():
        poll, created = Poll.objects.get_or_create(
            group=group,
            date=target_date,
            defaults={
                "shop": group.default_shop,
                "status": Poll.Status.OPEN,
                "opens_at": opens_at,
                "closes_at": closes_at,
            },
        )
    return poll, created


def notify_poll_opened(poll: Poll) -> None:
    site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
    poll_url = f"{site_url}/g/{poll.group.code}/"
    for m in poll.group.memberships.filter(active=True).select_related("user__profile"):
        profile = getattr(m.user, "profile", None)
        if profile and not profile.email_poll_opened:
            continue
        if m.user.email and not (profile and profile.is_deleted):
            queue_email(
                m.user.email,
                f"ChaiRound: {poll.group.name} poll is open!",
                f"Time for tea! Today's {poll.group.name} poll is open until {timezone.localtime(poll.closes_at):%I:%M %p}.\n\nVote here: {poll_url}",
            )


def close_poll_and_finalize(poll: Poll) -> tuple[PayerPick | None, Bill | None]:
    """
    Close the poll, pick the payer, generate the bill idempotently, and notify the payer.
    """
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
                f"ChaiRound: You are today's payer for {poll.group.name}!",
                f"It's your round today for {poll.group.name}! Total bill: {total_str}.\n\nView bill & payments: {site_url}/g/{poll.group.code}/",
            )

    return pick, bill


def build_poll_state(poll: Poll) -> dict[str, Any]:
    """Build JSON-serializable live poll state for WebSockets & initial template hydration."""
    members = list(
        poll.group.memberships.filter(active=True)
        .select_related("user__profile")
        .order_by("joined_at", "id")
    )
    votes_by_member = {
        v.member_id: v
        for v in poll.votes.select_related("item", "member__user__profile")
    }

    items = []
    item_counts: dict[int, int] = {}
    if poll.shop:
        for item in poll.shop.items.filter(active=True).order_by("name", "id"):
            item_counts[item.id] = 0
            items.append({"id": item.id, "name": item.name, "price": str(item.price)})

    member_rows = []
    voted_count = 0
    for m in members:
        v = votes_by_member.get(m.id)
        if v:
            voted_count += 1
            if not v.is_skip and v.item_id in item_counts:
                item_counts[v.item_id] += v.quantity
            choice_label = "Not today" if v.is_skip else (f"{v.item.name} × {v.quantity}" if v.item else "Not today")
        else:
            choice_label = "Pending"
        member_rows.append(
            {
                "id": m.id,
                "name": m.display_name,
                "has_voted": v is not None,
                "is_skip": bool(v and v.is_skip),
                "choice": choice_label,
            }
        )

    for item in items:
        item["count"] = item_counts.get(item["id"], 0)

    pick_data = None
    pick = PayerPick.objects.select_related("member__user__profile").filter(poll=poll).first()
    if pick:
        pick_data = {
            "member_id": pick.member_id,
            "name": pick.member.display_name,
            "kind": pick.get_kind_display(),
            "spinner": pick.spinner_data,
        }

    return {
        "poll": {
            "id": poll.id,
            "date": poll.date.isoformat(),
            "status": poll.status,
            "shop_name": poll.shop.name if poll.shop else "No shop selected",
            "opens_at": poll.opens_at.isoformat(),
            "closes_at": poll.closes_at.isoformat(),
        },
        "items": items,
        "members": member_rows,
        "voted_count": voted_count,
        "total_members": len(members),
        "payer_pick": pick_data,
    }


def make_upi_link_and_qr(upi_id: str, payee_name: str, amount: Decimal, note: str) -> tuple[str, str]:
    """Return (upi://pay deep link, inline SVG QR code)."""
    if not upi_id:
        return "", ""
    upi_url = (
        f"upi://pay?pa={quote(upi_id)}&pn={quote(payee_name)}"
        f"&am={amount:.2f}&cu=INR&tn={quote(note)}"
    )
    qr = segno.make(upi_url, error="m")
    buf = io.BytesIO()
    qr.svg(buf, scale=4, border=2, xmldecl=False)
    return upi_url, buf.getvalue().decode("utf-8")


def compute_group_ledger(group: Group) -> list[dict[str, Any]]:
    """
    Compute outstanding unpaid dues per (debtor -> creditor) pair in `group`.
    """
    unpaid_payments = (
        Payment.objects.filter(
            bill_line__bill__group=group,
            status__in=[Payment.Status.PENDING, Payment.Status.MARKED_PAID],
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
