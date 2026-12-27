from decimal import Decimal

from django.db.models import Sum
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from tea.models import Bill, BillLine, Group, Membership, PayerPick, Payment, Poll, Vote
from tea.poll_service import (
    _format_order_entry_label,
    build_order_summary,
    get_effective_items_for_poll,
    get_poll_shop_label,
    make_upi_link_and_qr,
)
from .permissions import IsGroupMember


def compute_my_pending_dues(group: Group, membership: Membership) -> dict:
    """Return summary and full list of polls where `membership` has yet to pay."""
    unpaid_lines = list(
        BillLine.objects.filter(
            bill__group=group,
            bill__poll__deleted_at__isnull=True,
            member=membership,
            payment__status__in=[
                Payment.Status.PENDING,
                Payment.Status.REQUESTED,
                Payment.Status.MARKED_PAID,
            ],
        )
        .exclude(bill__payer_id=membership.id)
        .select_related(
            "bill__poll__schedule",
            "bill__payer__user__profile",
            "payment",
        )
        .order_by("-bill__poll__date", "-bill__poll__id")
    )

    total_i_owe = Decimal("0.00")
    unpaid_polls = []
    for ln in unpaid_lines:
        total_i_owe += ln.amount
        poll = ln.bill.poll
        payer = ln.bill.payer
        payer_prof = getattr(payer.user, "profile", None)
        upi_url = ""
        if payer_prof and payer_prof.upi_id:
            upi_url, _ = make_upi_link_and_qr(
                payer_prof.upi_id,
                payer.display_name,
                ln.amount,
                f"ChaiRound {group.name} {poll.date}",
            )
        unpaid_polls.append(
            {
                "poll_id": poll.id,
                "bill_id": ln.bill_id,
                "line_id": ln.id,
                "title": poll.display_title,
                "date": poll.date.isoformat(),
                "payer_id": payer.id,
                "payer_name": payer.display_name,
                "payer_avatar_url": (payer_prof.get_avatar_payload().get("avatar_url") or "") if payer_prof else "",
                "item_name": ln.item_name_snapshot,
                "amount": str(ln.amount),
                "payment_id": ln.payment.id if hasattr(ln, "payment") else None,
                "payment_status": ln.payment.status if hasattr(ln, "payment") else "pending",
                "upi_url": upi_url,
            }
        )

    owed_to_me_agg = (
        BillLine.objects.filter(
            bill__group=group,
            bill__poll__deleted_at__isnull=True,
            bill__payer_id=membership.id,
            payment__status__in=[
                Payment.Status.PENDING,
                Payment.Status.REQUESTED,
                Payment.Status.MARKED_PAID,
            ],
        )
        .exclude(member_id=membership.id)
        .aggregate(total=Sum("amount"))
    )
    total_owed_to_me = owed_to_me_agg["total"] or Decimal("0.00")

    return {
        "total_i_owe": str(total_i_owe),
        "total_owed_to_me": str(total_owed_to_me),
        "unpaid_poll_count": len(unpaid_polls),
        "unpaid_polls": unpaid_polls,
    }


def serialize_timeline_poll(poll: Poll, group: Group, membership: Membership, active_members: list[Membership]) -> dict:
    pick = PayerPick.objects.select_related("member__user__profile").filter(poll=poll).first()
    payer_payload = None
    if pick:
        pp = getattr(pick.member.user, "profile", None)
        payer_payload = {
            "member_id": pick.member_id,
            "name": pick.member.display_name,
            "kind": pick.get_kind_display(),
            "avatar_url": (pp.get_avatar_payload().get("avatar_url") or "") if pp else "",
            "is_me": pick.member_id == membership.id,
        }

    votes_by_member = {
        v.member_id: v
        for v in poll.votes.select_related("item").prefetch_related("vote_items__item")
    }
    my_vote = votes_by_member.get(membership.id)
    my_vote_payload = None
    if my_vote:
        entries = my_vote.get_order_entries()
        my_vote_payload = {
            "is_skip": my_vote.is_skip,
            "summary": "Not today" if my_vote.is_skip else ", ".join(_format_order_entry_label(it, q, ns) for it, q, ns in entries),
            "items": [
                {
                    "item_id": str(it.id),
                    "name": it.name,
                    "quantity": q,
                    "without_sugar_qty": ns,
                }
                for it, q, ns in entries
            ],
        }

    member_rows = []
    voted_count = 0
    for m in active_members:
        v = votes_by_member.get(m.id)
        if v is not None:
            voted_count += 1
            if v.is_skip:
                choice_label = "Not today"
            else:
                choice_label = ", ".join(_format_order_entry_label(it, q, ns) for it, q, ns in v.get_order_entries()) or "Ordered"
        else:
            choice_label = "Pending"
        mp = getattr(m.user, "profile", None)
        member_rows.append(
            {
                "id": m.id,
                "name": m.display_name,
                "has_voted": v is not None,
                "is_skip": bool(v and v.is_skip),
                "choice": choice_label,
                "is_admin": m.is_owner,
                "is_payer": bool(pick and pick.member_id == m.id),
                "avatar_url": (mp.get_avatar_payload().get("avatar_url") or "") if mp else "",
            }
        )

    bill_payload = None
    bill = Bill.objects.filter(poll=poll).select_related("payer__user__profile").first()
    if bill:
        lines = list(bill.lines.select_related("payment"))
        my_line = next((ln for ln in lines if ln.member_id == membership.id), None)
        unpaid_count = sum(
            1
            for ln in lines
            if ln.member_id != bill.payer_id
            and getattr(getattr(ln, "payment", None), "status", "pending")
            in (Payment.Status.PENDING, Payment.Status.REQUESTED, Payment.Status.MARKED_PAID)
        )
        my_status = my_line.payment.status if my_line and hasattr(my_line, "payment") else None
        is_unpaid_by_me = bool(
            my_line
            and bill.payer_id != membership.id
            and my_status in (Payment.Status.PENDING, Payment.Status.REQUESTED, Payment.Status.MARKED_PAID)
        )
        bill_payload = {
            "id": bill.id,
            "total_amount": str(bill.total_amount),
            "payer_id": bill.payer_id,
            "payer_name": bill.payer.display_name,
            "is_payer": bill.payer_id == membership.id,
            "is_locked": bill.is_locked,
            "unpaid_count": unpaid_count,
            "my_amount": str(my_line.amount) if my_line else None,
            "my_payment_id": my_line.payment.id if my_line and hasattr(my_line, "payment") else None,
            "my_payment_status": my_status,
            "is_unpaid_by_me": is_unpaid_by_me,
        }

    eff_close = poll.auto_close_at or poll.closes_at
    items = get_effective_items_for_poll(poll) if poll.status == Poll.Status.OPEN else []
    custom_by_member = {}
    for ci in poll.custom_items.select_related("member").order_by("created_at", "id"):
        custom_by_member.setdefault(ci.member_id, []).append(ci)
    order_summary = build_order_summary(
        poll,
        active_member_ids={m.id for m in active_members},
        votes_by_member=votes_by_member,
        custom_by_member=custom_by_member,
    )

    return {
        "id": poll.id,
        "kind": poll.kind,
        "title": poll.display_title,
        "date": poll.date.isoformat(),
        "status": poll.status,
        "shop_name": get_poll_shop_label(poll),
        "opens_at": poll.opens_at.isoformat(),
        "closes_at": eff_close.isoformat(),
        "voted_count": voted_count,
        "total_members": len(active_members),
        "payer": payer_payload,
        "my_vote": my_vote_payload,
        "items": items,
        "order_summary": order_summary,
        "members": member_rows,
        "bill": bill_payload,
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsGroupMember])
def group_timeline_api(request, code: str):
    """
    Paginated chat-like timeline of polls for a group.
    Use `?before_id=<id>&limit=<10>` when scrolling UP to load older polls.
    Returned `polls` slice is ordered chronologically (oldest -> newest) so the
    latest poll sits at the bottom like WhatsApp.
    """
    group = request.tea_group
    membership = request.tea_membership

    try:
        limit = max(1, min(30, int(request.GET.get("limit", 10))))
    except (TypeError, ValueError):
        limit = 10

    qs = Poll.objects.filter(group=group, deleted_at__isnull=True).select_related("shop", "schedule")
    before_id = request.GET.get("before_id")
    if before_id and str(before_id).isdigit():
        qs = qs.filter(id__lt=int(before_id))

    rows = list(qs.order_by("-date", "-opens_at", "-id")[: limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    # Reverse so oldest is first and newest is at the bottom
    rows.reverse()

    active_members = list(
        group.memberships.filter(active=True).select_related("user__profile").order_by("joined_at", "id")
    )
    polls_data = [serialize_timeline_poll(p, group, membership, active_members) for p in rows]
    next_before_id = rows[0].id if (has_more and rows) else None

    return Response(
        {
            "polls": polls_data,
            "has_more": has_more,
            "next_before_id": next_before_id,
            "pending_dues": compute_my_pending_dues(group, membership),
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated, IsGroupMember])
def group_my_dues_api(request, code: str):
    """Return every poll in this group where the current user has yet to pay."""
    return Response(compute_my_pending_dues(request.tea_group, request.tea_membership))
