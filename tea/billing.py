from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction
from django.utils import timezone
from .models import Bill, BillLine, CustomOrderItem, GroupItemPrice, PayerPick, Payment, Poll, Vote


def _round_rupee(val: Decimal) -> Decimal:
    return val.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def compute_member_order_snapshot(
    vote: Vote | None,
    custom_items: list[CustomOrderItem],
    price_overrides: dict[int, Decimal],
) -> tuple[Decimal, str, Decimal, int, bool]:
    """
    Combine a member's menu vote items and any one-time CustomOrderItem rows.
    Returns (subtotal, label, unit_price_snapshot, quantity_snapshot, has_unpriced_items).
    """
    parts: list[str] = []
    subtotal = Decimal("0.00")
    has_unpriced = False
    single_entry = None
    entry_count = 0

    if vote and not vote.is_skip:
        menu_items = vote.get_order_items()
        for it, q in menu_items:
            up = price_overrides.get(it.id, it.price)
            subtotal += up * q
            parts.append(f"{it.name} × {q}" if q > 1 else it.name)
            single_entry = (it.name, up, q)
            entry_count += 1

    for ci in custom_items:
        q = ci.quantity
        if ci.unit_price is None:
            has_unpriced = True
            parts.append(f"{ci.name} × {q} (TBD)" if q > 1 else f"{ci.name} (TBD)")
            single_entry = (f"{ci.name} (TBD)", Decimal("0.00"), q)
        else:
            subtotal += ci.unit_price * q
            parts.append(f"{ci.name} × {q}" if q > 1 else ci.name)
            single_entry = (ci.name, ci.unit_price, q)
        entry_count += 1

    if entry_count == 1 and single_entry is not None:
        return (subtotal, single_entry[0][:120], single_entry[1], single_entry[2], has_unpriced)
    label = ", ".join(parts)[:120]
    return (subtotal, label, subtotal, 1, has_unpriced)


def generate_bill_for_poll(poll: Poll) -> Bill | None:
    """
    Generate today's Bill and BillLines idempotently when a poll closes.
    Includes both menu votes and one-time CustomOrderItem rows.
    Uses GroupItemPrice override if present, and adds rounding difference to payer's line.
    """
    with transaction.atomic():
        poll = Poll.objects.select_for_update().get(pk=poll.pk)
        existing = Bill.objects.filter(poll=poll).first()
        if existing:
            return existing

        pick = PayerPick.objects.select_related("member").filter(poll=poll).first()
        if not pick:
            return None

        votes = list(
            poll.votes.filter(is_skip=False, item__isnull=False, member__active=True)
            .select_related("item", "member")
            .prefetch_related("vote_items__item")
            .order_by("member_id")
        )
        custom_qs = list(
            poll.custom_items.filter(member__active=True)
            .select_related("member")
            .order_by("created_at", "id")
        )
        votes_by_member = {v.member_id: v for v in votes}
        custom_by_member: dict[int, list[CustomOrderItem]] = {}
        members_by_id = {v.member_id: v.member for v in votes}
        for ci in custom_qs:
            custom_by_member.setdefault(ci.member_id, []).append(ci)
            members_by_id.setdefault(ci.member_id, ci.member)

        if not members_by_id:
            return None

        price_overrides = {
            gp.item_id: gp.price
            for gp in GroupItemPrice.objects.filter(group=poll.group)
        }

        ordered_member_ids = sorted(members_by_id.keys())
        snapshots: dict[int, tuple[Decimal, str, Decimal, int, bool]] = {
            mid: compute_member_order_snapshot(
                votes_by_member.get(mid),
                custom_by_member.get(mid, []),
                price_overrides,
            )
            for mid in ordered_member_ids
        }

        items_total = sum((s[0] for s in snapshots.values()), Decimal("0.00"))
        if poll.extra_charge_type == Poll.ExtraChargeType.FLAT:
            extra_total = poll.extra_charge_value
        elif poll.extra_charge_type == Poll.ExtraChargeType.PERCENT:
            extra_total = (items_total * poll.extra_charge_value / Decimal("100")).quantize(Decimal("0.01"))
        else:
            extra_total = Decimal("0.00")

        exact_total = (items_total + extra_total).quantize(Decimal("0.01"))
        n = Decimal(len(ordered_member_ids))
        extra_per_person = (extra_total / n).quantize(Decimal("0.01"))

        bill = Bill.objects.create(
            poll=poll,
            group=poll.group,
            payer=pick.member,
            total_amount=exact_total,
            extra_charges_total=extra_total,
        )

        payer_mid = None
        non_payer_sum = Decimal("0.00")
        now = timezone.now()

        for mid in ordered_member_ids:
            if mid == pick.member_id:
                payer_mid = mid
                continue
            sub, snap_name, snap_up, snap_qty, has_unpriced = snapshots[mid]
            raw_amt = sub + extra_per_person
            rounded_amt = _round_rupee(raw_amt)
            non_payer_sum += rounded_amt
            line = BillLine.objects.create(
                bill=bill,
                member=members_by_id[mid],
                item_name_snapshot=snap_name,
                unit_price_snapshot=snap_up,
                quantity=snap_qty,
                share_of_extras=extra_per_person,
                amount=rounded_amt,
                has_unpriced_items=has_unpriced,
            )
            Payment.objects.create(bill_line=line, status=Payment.Status.PENDING)

        if payer_mid is not None:
            _, p_name, p_up, p_qty, p_unpriced = snapshots[payer_mid]
            payer_amt = exact_total - non_payer_sum
            payer_line = BillLine.objects.create(
                bill=bill,
                member=members_by_id[payer_mid],
                item_name_snapshot=p_name,
                unit_price_snapshot=p_up,
                quantity=p_qty,
                share_of_extras=extra_per_person,
                amount=payer_amt,
                has_unpriced_items=p_unpriced,
            )
            Payment.objects.create(
                bill_line=payer_line,
                status=Payment.Status.CONFIRMED,
                method="self",
                marked_by=members_by_id[payer_mid].user,
                marked_at=now,
            )

        return bill


def recalculate_bill_for_member(bill: Bill, member) -> BillLine | None:
    """
    Recompute `member`'s BillLine (creating or deleting it if needed) and `bill.total_amount`
    after a CustomOrderItem is added, updated, or deleted on a closed bill/split.
    """
    with transaction.atomic():
        bill = Bill.objects.select_for_update().get(pk=bill.pk)
        poll = bill.poll
        vote = (
            Vote.objects.filter(poll=poll, member=member, is_skip=False, item__isnull=False)
            .select_related("item")
            .prefetch_related("vote_items__item")
            .first()
        )
        custom_items = list(
            CustomOrderItem.objects.filter(poll=poll, member=member).order_by("created_at", "id")
        )
        price_overrides = {
            gp.item_id: gp.price
            for gp in GroupItemPrice.objects.filter(group=bill.group)
        }

        existing_line = BillLine.objects.filter(bill=bill, member=member).first()
        if not vote and not custom_items:
            if existing_line:
                existing_line.delete()
            new_total = sum((ln.amount for ln in bill.lines.all()), Decimal("0.00")).quantize(Decimal("0.01"))
            bill.total_amount = new_total
            bill.save(update_fields=["total_amount"])
            return None

        sub, snap_name, snap_up, snap_qty, has_unpriced = compute_member_order_snapshot(
            vote, custom_items, price_overrides
        )
        share_extras = existing_line.share_of_extras if existing_line else Decimal("0.00")
        rounded_amt = _round_rupee(sub + share_extras)

        if existing_line:
            existing_line.item_name_snapshot = snap_name
            existing_line.unit_price_snapshot = snap_up
            existing_line.quantity = snap_qty
            existing_line.amount = rounded_amt
            existing_line.has_unpriced_items = has_unpriced
            existing_line.save(
                update_fields=[
                    "item_name_snapshot",
                    "unit_price_snapshot",
                    "quantity",
                    "amount",
                    "has_unpriced_items",
                ]
            )
            line = existing_line
        else:
            line = BillLine.objects.create(
                bill=bill,
                member=member,
                item_name_snapshot=snap_name,
                unit_price_snapshot=snap_up,
                quantity=snap_qty,
                share_of_extras=share_extras,
                amount=rounded_amt,
                has_unpriced_items=has_unpriced,
            )
            is_payer = member.id == bill.payer_id
            Payment.objects.create(
                bill_line=line,
                status=Payment.Status.CONFIRMED if is_payer else Payment.Status.PENDING,
                method="self" if is_payer else "",
                marked_by=member.user if is_payer else None,
                marked_at=timezone.now() if is_payer else None,
            )

        new_total = sum((ln.amount for ln in bill.lines.all()), Decimal("0.00")).quantize(Decimal("0.01"))
        bill.total_amount = new_total
        bill.save(update_fields=["total_amount"])
        return line
