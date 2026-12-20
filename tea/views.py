import csv
import json
import secrets
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.services import get_or_create_profile
from core.email_service import queue_email
from core.utils import generate_room_code, is_rate_limited, sanitize_text
from .models import (
    AuditLog,
    Bill,
    BillAdjustment,
    BillLine,
    CycleMember,
    Group,
    GroupHoliday,
    Item,
    Membership,
    PayerPick,
    Payment,
    Poll,
    Shop,
    Vote,
)
from .poll_service import (
    build_poll_state,
    close_poll_and_finalize,
    compute_group_ledger,
    create_daily_poll,
    make_upi_link_and_qr,
    notify_poll_opened,
)
from .rotation import get_or_create_active_cycle, pick_payer_for_poll, repick_payer
from .billing import generate_bill_for_poll


def _get_group_and_membership(request, code: str, require_admin: bool = False) -> tuple[Group, Membership]:
    group = get_object_or_404(Group, code=code.upper())
    membership = Membership.objects.filter(
        group=group, user=request.user, active=True
    ).select_related("user__profile").first()
    if not membership:
        raise Http404()
    if require_admin and membership.role != Membership.Role.ADMIN:
        raise PermissionDenied("Group admin access required.")
    return group, membership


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


def home(request):
    if not request.user.is_authenticated:
        return render(request, "tea/landing.html")

    profile = get_or_create_profile(request.user)
    if not profile.onboarded:
        return redirect("accounts:profile")

    memberships = list(
        Membership.objects.filter(user=request.user, active=True)
        .select_related("group")
        .order_by("group__name")
    )
    today = timezone.localdate()
    group_cards = []
    for m in memberships:
        poll = Poll.objects.filter(group=m.group, date=today).select_related("shop").first()
        my_vote = Vote.objects.filter(poll=poll, member=m).select_related("item").first() if poll else None
        pick = PayerPick.objects.filter(poll=poll).select_related("member__user__profile").first() if poll else None
        bill = Bill.objects.filter(poll=poll).first() if poll else None
        my_line = BillLine.objects.filter(bill=bill, member=m).select_related("payment").first() if bill else None
        group_cards.append(
            {
                "group": m.group,
                "membership": m,
                "poll": poll,
                "my_vote": my_vote,
                "pick": pick,
                "bill": bill,
                "my_line": my_line,
            }
        )

    return render(
        request,
        "tea/home.html",
        {"group_cards": group_cards, "today": today},
    )


@login_required
def create_group(request):
    if request.method == "POST":
        name = sanitize_text(request.POST.get("name", ""), max_length=80)
        if len(name) < 2:
            return render(request, "tea/create_group.html", {"error": "Group name must be at least 2 characters."})

        weekdays = request.POST.getlist("weekdays") or ["0", "1", "2", "3", "4"]
        active_weekdays = ",".join(w for w in weekdays if w in {"0", "1", "2", "3", "4", "5", "6"}) or "0,1,2,3,4"
        open_str = request.POST.get("poll_open_time", "15:15")
        close_str = request.POST.get("poll_close_time", "15:45")
        try:
            open_t = time.fromisoformat(open_str)
            close_t = time.fromisoformat(close_str)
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
            Membership.objects.create(
                group=group, user=request.user, role=Membership.Role.ADMIN
            )
            get_or_create_active_cycle(group)

        return redirect("tea:group_home", code=group.code)

    return render(request, "tea/create_group.html")


@login_required
def join_group(request, invite_code: str = ""):
    code_input = (invite_code or request.POST.get("invite_code") or request.GET.get("code") or "").strip()
    if not code_input:
        return redirect("tea:home")

    group = Group.objects.filter(invite_code=code_input, invite_enabled=True).first()
    if not group:
        group = Group.objects.filter(code=code_input.upper(), invite_enabled=True).first()
    if not group:
        return render(request, "tea/join_invalid.html", status=404)

    with transaction.atomic():
        m, created = Membership.objects.get_or_create(
            group=group,
            user=request.user,
            defaults={"role": Membership.Role.MEMBER, "active": True},
        )
        if not created and not m.active:
            m.active = True
            m.left_at = None
            m.joined_at = timezone.now()
            m.save(update_fields=["active", "left_at", "joined_at"])
        get_or_create_active_cycle(group)

    return redirect("tea:group_home", code=group.code)


@login_required
def group_home(request, code: str):
    group, membership = _get_group_and_membership(request, code)
    today = timezone.localdate()
    poll = Poll.objects.filter(group=group, date=today).select_related("shop").first()

    # Handle voting POST
    if request.method == "POST" and poll and poll.status == Poll.Status.OPEN:
        if is_rate_limited(f"vote:{poll.id}:{membership.id}", limit=20, window_seconds=30):
            return redirect("tea:group_home", code=group.code)

        choice = request.POST.get("choice", "")
        if choice == "skip":
            Vote.objects.update_or_create(
                poll=poll,
                member=membership,
                defaults={"item": None, "quantity": 1, "is_skip": True},
            )
            _broadcast_poll(poll)
        else:
            try:
                item_id = int(choice)
                qty = max(1, min(5, int(request.POST.get("quantity", 1))))
                item = Item.objects.filter(id=item_id, shop=poll.shop, active=True).first()
                if item:
                    Vote.objects.update_or_create(
                        poll=poll,
                        member=membership,
                        defaults={"item": item, "quantity": qty, "is_skip": False},
                    )
                    _broadcast_poll(poll)
            except (TypeError, ValueError):
                pass
        return redirect("tea:group_home", code=group.code)

    poll_state = build_poll_state(poll) if poll else None
    my_vote = Vote.objects.filter(poll=poll, member=membership).first() if poll else None

    # "My usual" shortcut: last non-skip vote in this group
    last_order = (
        Vote.objects.filter(member=membership, is_skip=False, item__isnull=False)
        .select_related("item")
        .order_by("-updated_at")
        .first()
    )

    pick = PayerPick.objects.filter(poll=poll).select_related("member__user__profile").first() if poll else None
    bill = Bill.objects.filter(poll=poll).select_related("payer__user__profile").first() if poll else None
    bill_lines = (
        list(bill.lines.select_related("member__user__profile", "payment").order_by("member__joined_at"))
        if bill
        else []
    )
    my_line = next((ln for ln in bill_lines if ln.member_id == membership.id), None)

    upi_url = ""
    upi_qr_svg = ""
    if bill and my_line and bill.payer_id != membership.id:
        payer_profile = getattr(bill.payer.user, "profile", None)
        if payer_profile and payer_profile.upi_id:
            upi_url, upi_qr_svg = make_upi_link_and_qr(
                payer_profile.upi_id,
                bill.payer.display_name,
                my_line.amount,
                f"ChaiRound {group.name} {poll.date}",
            )

    site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
    poll_url = f"{site_url}/g/{group.code}/"
    wa_text = quote(f"ChaiRound ({group.name}): Vote for today's tea! {poll_url}")
    whatsapp_url = f"https://wa.me/?text={wa_text}"

    active_members = list(
        group.memberships.filter(active=True).select_related("user__profile").order_by("joined_at")
    )

    return render(
        request,
        "tea/group_home.html",
        {
            "group": group,
            "membership": membership,
            "is_admin": membership.role == Membership.Role.ADMIN,
            "poll": poll,
            "poll_state_json": json.dumps(poll_state) if poll_state else "null",
            "my_vote": my_vote,
            "last_order": last_order,
            "pick": pick,
            "bill": bill,
            "bill_lines": bill_lines,
            "my_line": my_line,
            "is_payer": bool(bill and bill.payer_id == membership.id),
            "upi_url": upi_url,
            "upi_qr_svg": upi_qr_svg,
            "whatsapp_url": whatsapp_url,
            "active_members": active_members,
        },
    )


@require_POST
@login_required
def poll_open_now(request, code: str):
    group, _ = _get_group_and_membership(request, code, require_admin=True)
    today = timezone.localdate()
    GroupHoliday.objects.filter(group=group, date=today).delete()
    tz = timezone.get_current_timezone()
    now = timezone.localtime(timezone.now())
    poll, created = Poll.objects.get_or_create(
        group=group,
        date=today,
        defaults={
            "shop": group.default_shop,
            "status": Poll.Status.OPEN,
            "opens_at": now,
            "closes_at": timezone.make_aware(datetime.combine(today, group.poll_close_time), tz)
            if timezone.make_aware(datetime.combine(today, group.poll_close_time), tz) > now
            else now + timedelta(minutes=30),
        },
    )
    if created:
        notify_poll_opened(poll)
    return redirect("tea:group_home", code=group.code)


@require_POST
@login_required
def poll_skip_today(request, code: str):
    group, _ = _get_group_and_membership(request, code, require_admin=True)
    today = timezone.localdate()
    GroupHoliday.objects.get_or_create(
        group=group, date=today, defaults={"reason": "Skipped by admin", "skipped_manually": True}
    )
    Poll.objects.filter(group=group, date=today, status=Poll.Status.OPEN).update(status=Poll.Status.SKIPPED)
    return redirect("tea:group_home", code=group.code)


@require_POST
@login_required
def poll_extend(request, code: str):
    group, _ = _get_group_and_membership(request, code, require_admin=True)
    today = timezone.localdate()
    poll = get_object_or_404(Poll, group=group, date=today, status=Poll.Status.OPEN)
    poll.closes_at = max(poll.closes_at, timezone.now()) + timedelta(minutes=15)
    poll.save(update_fields=["closes_at"])
    _broadcast_poll(poll)
    return redirect("tea:group_home", code=group.code)


@require_POST
@login_required
def poll_close_now(request, code: str):
    group, _ = _get_group_and_membership(request, code, require_admin=True)
    today = timezone.localdate()
    poll = get_object_or_404(Poll, group=group, date=today)
    pick, _ = close_poll_and_finalize(poll)
    if pick:
        _broadcast_poll(poll, pick=pick)
    return redirect("tea:group_home", code=group.code)


@require_POST
@login_required
def poll_repick(request, code: str):
    group, _ = _get_group_and_membership(request, code, require_admin=True)
    today = timezone.localdate()
    poll = get_object_or_404(Poll, group=group, date=today, status=Poll.Status.CLOSED)
    mode = request.POST.get("mode", "mark_absent")
    reason = sanitize_text(request.POST.get("reason", ""), max_length=200)

    try:
        if mode == "manual":
            member_id = int(request.POST.get("manual_member_id", 0))
            target = get_object_or_404(Membership, id=member_id, group=group, active=True)
            bill = Bill.objects.filter(poll=poll).first()
            if bill and bill.is_locked:
                raise ValueError("Cannot change payer after a payment is confirmed.")
            if bill:
                bill.delete()
            PayerPick.objects.filter(poll=poll).delete()
            pick = pick_payer_for_poll(poll, manual_member=target, actor=request.user, reason=reason)
            if pick:
                generate_bill_for_poll(poll)
            AuditLog.objects.create(
                group=group, actor=request.user, action="manual_payer", detail=f"Payer={target.display_name}, reason={reason}"
            )
        else:
            pick = repick_payer(poll, mode=mode, actor=request.user, reason=reason)
        if pick:
            _broadcast_poll(poll, pick=pick)
    except ValueError:
        pass

    return redirect("tea:group_home", code=group.code)


@require_POST
@login_required
def payment_mark_paid(request, code: str, payment_id: int):
    group, membership = _get_group_and_membership(request, code)
    payment = get_object_or_404(
        Payment, id=payment_id, bill_line__bill__group=group, bill_line__member=membership
    )
    if payment.status == Payment.Status.PENDING:
        payment.status = Payment.Status.MARKED_PAID
        payment.method = request.POST.get("method", "upi")[:16]
        payment.marked_by = request.user
        payment.marked_at = timezone.now()
        payment.save(update_fields=["status", "method", "marked_by", "marked_at"])
    return redirect("tea:group_home", code=group.code)


@require_POST
@login_required
def payment_confirm(request, code: str, payment_id: int):
    group, membership = _get_group_and_membership(request, code)
    payment = get_object_or_404(Payment, id=payment_id, bill_line__bill__group=group)
    bill = payment.bill_line.bill
    is_admin = membership.role == Membership.Role.ADMIN
    if bill.payer_id != membership.id and not is_admin:
        raise PermissionDenied("Only today's payer or a group admin can confirm payments.")

    payment.status = Payment.Status.CONFIRMED
    payment.method = request.POST.get("method", payment.method or "cash")[:16]
    payment.marked_by = request.user
    payment.marked_at = timezone.now()
    payment.save(update_fields=["status", "method", "marked_by", "marked_at"])

    if bill.payer_id != payment.bill_line.member_id and not bill.is_locked:
        bill.is_locked = True
        bill.save(update_fields=["is_locked"])

    if is_admin and bill.payer_id != membership.id:
        AuditLog.objects.create(
            group=group,
            actor=request.user,
            action="admin_confirm_payment",
            detail=f"Confirmed {payment.bill_line.member.display_name} on bill #{bill.id}",
        )
    return redirect(request.META.get("HTTP_REFERER") or "tea:group_home", code=group.code) if False else redirect("tea:group_home", code=group.code)


@require_POST
@login_required
def payment_confirm_all(request, code: str, bill_id: int):
    group, membership = _get_group_and_membership(request, code)
    bill = get_object_or_404(Bill, id=bill_id, group=group)
    is_admin = membership.role == Membership.Role.ADMIN
    if bill.payer_id != membership.id and not is_admin:
        raise PermissionDenied("Only today's payer or a group admin can confirm payments.")

    now = timezone.now()
    Payment.objects.filter(bill_line__bill=bill).exclude(status=Payment.Status.CONFIRMED).update(
        status=Payment.Status.CONFIRMED,
        marked_by=request.user,
        marked_at=now,
    )
    if bill.lines.exclude(member_id=bill.payer_id).exists() and not bill.is_locked:
        bill.is_locked = True
        bill.save(update_fields=["is_locked"])
    return redirect("tea:group_home", code=group.code)


@require_POST
@login_required
def payment_remind(request, code: str, payment_id: int):
    group, membership = _get_group_and_membership(request, code)
    payment = get_object_or_404(Payment, id=payment_id, bill_line__bill__group=group)
    bill = payment.bill_line.bill
    if bill.payer_id != membership.id and membership.role != Membership.Role.ADMIN:
        raise PermissionDenied("Only the payer or an admin can send reminders.")

    today = timezone.localdate()
    if payment.last_reminded_on == today:
        return redirect("tea:group_unpaid", code=group.code)

    debtor = payment.bill_line.member.user
    profile = getattr(debtor, "profile", None)
    if debtor.email and (not profile or (profile.email_bill_reminder and not profile.is_deleted)):
        site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
        queue_email(
            debtor.email,
            f"ChaiRound Reminder: Rs.{payment.bill_line.amount} due for {group.name}",
            f"Hi {payment.bill_line.member.display_name},\n\nYou owe {bill.payer.display_name} Rs.{payment.bill_line.amount} for {group.name} ({bill.poll.date}).\n\nPay or mark paid: {site_url}/g/{group.code}/unpaid/",
        )
        payment.last_reminded_on = today
        payment.save(update_fields=["last_reminded_on"])

    return redirect("tea:group_unpaid", code=group.code)


@login_required
def group_fairness(request, code: str):
    group, membership = _get_group_and_membership(request, code)
    is_admin = membership.role == Membership.Role.ADMIN

    if request.method == "POST" and is_admin:
        target_id = int(request.POST.get("member_id", 0))
        target = get_object_or_404(Membership, id=target_id, group=group)
        action = request.POST.get("action")
        reason = sanitize_text(request.POST.get("reason", ""), max_length=200) or "Admin adjustment"
        cycle = get_or_create_active_cycle(group)

        if action == "update_member_flags":
            target.catchup_turns = max(0, int(request.POST.get("catchup_turns", 0)))
            target.priority_flag = bool(request.POST.get("priority_flag"))
            target.priority_flag_at = timezone.now() if target.priority_flag else None
            target.save(update_fields=["catchup_turns", "priority_flag", "priority_flag_at"])

            excused = bool(request.POST.get("excused"))
            CycleMember.objects.filter(cycle=cycle, member=target).update(excused=excused)
            AuditLog.objects.create(
                group=group,
                actor=request.user,
                action="edit_fairness_flags",
                detail=f"{target.display_name}: catchup={target.catchup_turns}, priority={target.priority_flag}, excused={excused}, reason={reason}",
            )
        return redirect("tea:group_fairness", code=group.code)

    cycle = get_or_create_active_cycle(group)
    cycle_entries = list(
        cycle.cycle_members.select_related("member__user__profile", "paid_poll")
        .filter(member__active=True)
        .order_by("member__joined_at")
    )
    all_time_stats = (
        Membership.objects.filter(group=group)
        .select_related("user__profile")
        .annotate(
            times_paid=Count("fronted_bills", distinct=True),
            total_fronted=Sum("fronted_bills__total_amount"),
        )
        .order_by("-times_paid", "joined_at")
    )

    return render(
        request,
        "tea/fairness.html",
        {
            "group": group,
            "membership": membership,
            "is_admin": is_admin,
            "cycle": cycle,
            "cycle_entries": cycle_entries,
            "all_time_stats": all_time_stats,
        },
    )


@login_required
def group_unpaid(request, code: str):
    group, membership = _get_group_and_membership(request, code)
    ledger = compute_group_ledger(group)
    unpaid_payments = list(
        Payment.objects.filter(
            bill_line__bill__group=group,
            status__in=[Payment.Status.PENDING, Payment.Status.MARKED_PAID],
        )
        .select_related(
            "bill_line__bill__poll",
            "bill_line__bill__payer__user__profile",
            "bill_line__member__user__profile",
        )
        .order_by("-bill_line__bill__created_at")
    )
    return render(
        request,
        "tea/unpaid.html",
        {
            "group": group,
            "membership": membership,
            "is_admin": membership.role == Membership.Role.ADMIN,
            "ledger": ledger,
            "unpaid_payments": unpaid_payments,
            "today": timezone.localdate(),
        },
    )


@login_required
def group_history(request, code: str):
    group, membership = _get_group_and_membership(request, code)
    bills = list(
        Bill.objects.filter(group=group)
        .select_related("poll", "payer__user__profile", "poll__payer_pick")
        .order_by("-poll__date")[:50]
    )
    today = timezone.localdate()
    month_start = today.replace(day=1)
    monthly_members = (
        Membership.objects.filter(group=group)
        .select_related("user__profile")
        .annotate(
            consumed=Sum("bill_lines__amount"),
            fronted=Sum("fronted_bills__total_amount"),
        )
        .order_by("joined_at")
    )
    audit_logs = group.audit_logs.select_related("actor")[:30]

    return render(
        request,
        "tea/history.html",
        {
            "group": group,
            "membership": membership,
            "is_admin": membership.role == Membership.Role.ADMIN,
            "bills": bills,
            "monthly_members": monthly_members,
            "audit_logs": audit_logs,
        },
    )


@login_required
def group_history_csv(request, code: str):
    group, _ = _get_group_and_membership(request, code, require_admin=True)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="chairound-{group.code}-bills.csv"'
    writer = csv.writer(response)
    writer.writerow(["Date", "Payer", "Member", "Item", "Qty", "Unit Price", "Extras Share", "Total", "Payment Status"])
    lines = (
        BillLine.objects.filter(bill__group=group)
        .select_related("bill__poll", "bill__payer__user__profile", "member__user__profile", "payment")
        .order_by("-bill__poll__date")
    )
    for ln in lines:
        writer.writerow([
            ln.bill.poll.date.isoformat(),
            ln.bill.payer.display_name,
            ln.member.display_name,
            ln.item_name_snapshot,
            ln.quantity,
            ln.unit_price_snapshot,
            ln.share_of_extras,
            ln.amount,
            ln.payment.status if hasattr(ln, "payment") else "",
        ])
    return response


@login_required
def group_menu(request, code: str):
    group, membership = _get_group_and_membership(request, code)
    is_admin = membership.role == Membership.Role.ADMIN

    if request.method == "POST" and is_admin:
        action = request.POST.get("action")
        if action == "create_shop":
            name = sanitize_text(request.POST.get("name", ""), max_length=80)
            note = sanitize_text(request.POST.get("note", ""), max_length=200)
            if name:
                shop = Shop.objects.create(group=group, name=name, note=note)
                if not group.default_shop:
                    group.default_shop = shop
                    group.save(update_fields=["default_shop"])
        elif action == "add_item":
            shop = get_object_or_404(Shop, id=int(request.POST.get("shop_id", 0)), group=group)
            name = sanitize_text(request.POST.get("name", ""), max_length=80)
            try:
                price = Decimal(request.POST.get("price", "0"))
                if name and price >= 0:
                    Item.objects.create(shop=shop, name=name, price=price, active=True)
            except InvalidOperation:
                pass
        elif action == "toggle_item":
            item = get_object_or_404(Item, id=int(request.POST.get("item_id", 0)), shop__group=group)
            item.active = not item.active
            item.save(update_fields=["active"])
        elif action == "update_price":
            item = get_object_or_404(Item, id=int(request.POST.get("item_id", 0)), shop__group=group)
            try:
                price = Decimal(request.POST.get("price", "0"))
                if price >= 0:
                    item.price = price
                    item.save(update_fields=["price"])
            except InvalidOperation:
                pass
        elif action == "set_default_shop":
            shop = get_object_or_404(Shop, id=int(request.POST.get("shop_id", 0)), group=group)
            group.default_shop = shop
            group.save(update_fields=["default_shop"])
        elif action == "set_today_shop":
            today = timezone.localdate()
            poll = Poll.objects.filter(group=group, date=today, status=Poll.Status.OPEN).first()
            if poll:
                shop = get_object_or_404(Shop, id=int(request.POST.get("shop_id", 0)), group=group)
                poll.shop = shop
                poll.extra_charge_type = request.POST.get("extra_charge_type", Poll.ExtraChargeType.NONE)
                try:
                    poll.extra_charge_value = Decimal(request.POST.get("extra_charge_value", "0") or "0")
                except InvalidOperation:
                    poll.extra_charge_value = Decimal("0.00")
                poll.save(update_fields=["shop", "extra_charge_type", "extra_charge_value"])
                _broadcast_poll(poll)
        return redirect("tea:group_menu", code=group.code)

    shops = group.shops.prefetch_related("items").all()
    today_poll = Poll.objects.filter(group=group, date=timezone.localdate(), status=Poll.Status.OPEN).first()
    return render(
        request,
        "tea/menu.html",
        {
            "group": group,
            "membership": membership,
            "is_admin": is_admin,
            "shops": shops,
            "today_poll": today_poll,
        },
    )


@login_required
def group_settings(request, code: str):
    group, membership = _get_group_and_membership(request, code)
    is_admin = membership.role == Membership.Role.ADMIN
    invite_msg = ""

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "leave_group":
            membership.active = False
            membership.left_at = timezone.now()
            membership.save(update_fields=["active", "left_at"])
            return redirect("tea:home")

        if not is_admin:
            raise PermissionDenied("Group admin access required.")

        if action == "update_schedule":
            name = sanitize_text(request.POST.get("name", ""), max_length=80)
            if len(name) >= 2:
                group.name = name
            weekdays = request.POST.getlist("weekdays")
            if weekdays:
                group.active_weekdays = ",".join(w for w in weekdays if w in {"0", "1", "2", "3", "4", "5", "6"})
            try:
                group.poll_open_time = time.fromisoformat(request.POST.get("poll_open_time", "15:15"))
                group.poll_close_time = time.fromisoformat(request.POST.get("poll_close_time", "15:45"))
            except ValueError:
                pass
            group.save()
        elif action == "regen_invite":
            group.invite_code = secrets.token_urlsafe(8)
            group.invite_enabled = True
            group.save(update_fields=["invite_code", "invite_enabled"])
        elif action == "toggle_invite":
            group.invite_enabled = not group.invite_enabled
            group.save(update_fields=["invite_enabled"])
        elif action == "invite_email":
            email = request.POST.get("email", "").strip().lower()
            try:
                validate_email(email)
                site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
                queue_email(
                    email,
                    f"You're invited to {group.name} on ChaiRound!",
                    f"Join our daily tea round '{group.name}': {site_url}/join/{group.invite_code}/",
                )
                invite_msg = f"Invite sent to {email}."
            except Exception:
                invite_msg = "Please enter a valid email address."
        elif action == "add_holiday":
            try:
                h_date = date.fromisoformat(request.POST.get("date", ""))
                reason = sanitize_text(request.POST.get("reason", ""), max_length=100)
                GroupHoliday.objects.get_or_create(group=group, date=h_date, defaults={"reason": reason})
            except ValueError:
                pass
        elif action == "remove_holiday":
            GroupHoliday.objects.filter(id=int(request.POST.get("holiday_id", 0)), group=group).delete()
        elif action == "toggle_role":
            target = get_object_or_404(Membership, id=int(request.POST.get("member_id", 0)), group=group, active=True)
            if target.id != membership.id:
                target.role = Membership.Role.ADMIN if target.role == Membership.Role.MEMBER else Membership.Role.MEMBER
                target.save(update_fields=["role"])
        elif action == "remove_member":
            target = get_object_or_404(Membership, id=int(request.POST.get("member_id", 0)), group=group, active=True)
            if target.id != membership.id:
                target.active = False
                target.left_at = timezone.now()
                target.save(update_fields=["active", "left_at"])
                AuditLog.objects.create(
                    group=group, actor=request.user, action="remove_member", detail=f"Removed {target.display_name}"
                )

        if not invite_msg:
            return redirect("tea:group_settings", code=group.code)

    members = group.memberships.filter(active=True).select_related("user__profile").order_by("joined_at")
    holidays = group.holidays.order_by("-date")[:20]
    site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
    invite_url = f"{site_url}/join/{group.invite_code}/"

    return render(
        request,
        "tea/settings.html",
        {
            "group": group,
            "membership": membership,
            "is_admin": is_admin,
            "members": members,
            "holidays": holidays,
            "invite_url": invite_url,
            "invite_msg": invite_msg,
        },
    )
