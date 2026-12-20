from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction
from django.utils import timezone
from .models import Bill, BillLine, GroupItemPrice, PayerPick, Payment, Poll


def _round_rupee(val: Decimal) -> Decimal:
    return val.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def generate_bill_for_poll(poll: Poll) -> Bill | None:
    """
    Generate today's Bill and BillLines idempotently when a poll closes.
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

        orders = list(
            poll.votes.filter(is_skip=False, item__isnull=False, member__active=True)
            .select_related("item", "member")
            .prefetch_related("vote_items__item")
            .order_by("member_id")
        )
        if not orders:
            return None

        price_overrides = {
            gp.item_id: gp.price
            for gp in GroupItemPrice.objects.filter(group=poll.group)
        }

        def order_subtotal_and_snapshot(v) -> tuple[Decimal, str, Decimal, int]:
            items = v.get_order_items()
            if len(items) == 1:
                it, q = items[0]
                up = price_overrides.get(it.id, it.price)
                return (up * q, it.name, up, q)
            sub = sum((price_overrides.get(it.id, it.price) * q for it, q in items), Decimal("0.00"))
            label = ", ".join(f"{it.name} × {q}" for it, q in items)[:120]
            return (sub, label, sub, 1)

        items_total = sum((order_subtotal_and_snapshot(v)[0] for v in orders), Decimal("0.00"))
        if poll.extra_charge_type == Poll.ExtraChargeType.FLAT:
            extra_total = poll.extra_charge_value
        elif poll.extra_charge_type == Poll.ExtraChargeType.PERCENT:
            extra_total = (items_total * poll.extra_charge_value / Decimal("100")).quantize(Decimal("0.01"))
        else:
            extra_total = Decimal("0.00")

        exact_total = (items_total + extra_total).quantize(Decimal("0.01"))
        n = Decimal(len(orders))
        extra_per_person = (extra_total / n).quantize(Decimal("0.01"))

        bill = Bill.objects.create(
            poll=poll,
            group=poll.group,
            payer=pick.member,
            total_amount=exact_total,
            extra_charges_total=extra_total,
        )

        payer_order = None
        non_payer_sum = Decimal("0.00")
        now = timezone.now()

        for v in orders:
            if v.member_id == pick.member_id:
                payer_order = v
                continue
            sub, snap_name, snap_up, snap_qty = order_subtotal_and_snapshot(v)
            raw_amt = sub + extra_per_person
            rounded_amt = _round_rupee(raw_amt)
            non_payer_sum += rounded_amt
            line = BillLine.objects.create(
                bill=bill,
                member=v.member,
                item_name_snapshot=snap_name,
                unit_price_snapshot=snap_up,
                quantity=snap_qty,
                share_of_extras=extra_per_person,
                amount=rounded_amt,
            )
            Payment.objects.create(bill_line=line, status=Payment.Status.PENDING)

        if payer_order is not None:
            _, p_name, p_up, p_qty = order_subtotal_and_snapshot(payer_order)
            payer_amt = exact_total - non_payer_sum
            payer_line = BillLine.objects.create(
                bill=bill,
                member=payer_order.member,
                item_name_snapshot=p_name,
                unit_price_snapshot=p_up,
                quantity=p_qty,
                share_of_extras=extra_per_person,
                amount=payer_amt,
            )
            Payment.objects.create(
                bill_line=payer_line,
                status=Payment.Status.CONFIRMED,
                method="self",
                marked_by=payer_order.member.user,
                marked_at=now,
            )

        return bill
