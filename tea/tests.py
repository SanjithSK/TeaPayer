from datetime import date, time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone

from accounts.services import get_or_create_profile
from tea.billing import generate_bill_for_poll
from tea.models import (
    Bill,
    CycleMember,
    Group,
    GroupHoliday,
    Item,
    Membership,
    PayerPick,
    Payment,
    Poll,
    RotationCycle,
    Shop,
    Vote,
)
from tea.poll_service import close_poll_and_finalize, create_daily_poll
from tea.rotation import get_or_create_active_cycle, pick_payer_for_poll, repick_payer
from tea.tasks import sweep_daily_polls

User = get_user_model()


def _make_user(name: str):
    u = User.objects.create_user(username=name.lower(), email=f"{name.lower()}@test.local")
    u.set_unusable_password()
    u.save()
    p = get_or_create_profile(u)
    p.display_name = name
    p.onboarded = True
    p.save()
    return u


class RotationAndBillingTests(TestCase):
    def setUp(self):
        self.users = [_make_user(f"User{i}") for i in range(10)]
        self.group = Group.objects.create(
            name="4pm Tea",
            active_weekdays="0,1,2,3,4,5,6",
            poll_open_time=time(15, 15),
            poll_close_time=time(15, 45),
            created_by=self.users[0],
        )
        self.members = [
            Membership.objects.create(
                group=self.group,
                user=u,
                role=Membership.Role.ADMIN if i == 0 else Membership.Role.MEMBER,
            )
            for i, u in enumerate(self.users)
        ]
        self.shop = Shop.objects.create(group=self.group, name="Chai Stall")
        self.group.default_shop = self.shop
        self.group.save()
        self.item = Item.objects.create(shop=self.shop, name="Chai", price=Decimal("10.00"))
        get_or_create_active_cycle(self.group)

    def _run_day(self, d: date, skip_indices: set[int] | None = None):
        skip_indices = skip_indices or set()
        poll, _ = create_daily_poll(self.group, target_date=d)
        for i, m in enumerate(self.members):
            if i in skip_indices:
                Vote.objects.create(poll=poll, member=m, is_skip=True)
            else:
                Vote.objects.create(poll=poll, member=m, item=self.item, quantity=1, is_skip=False)
        poll.status = Poll.Status.CLOSED
        poll.save()
        pick = pick_payer_for_poll(poll)
        bill = generate_bill_for_poll(poll)
        return poll, pick, bill

    def test_basic_10_member_rotation_no_repeat_until_reset(self):
        d = date(2026, 1, 5)
        payers = []
        for day in range(10):
            _, pick, _ = self._run_day(d + timedelta(days=day))
            payers.append(pick.member_id)
        self.assertEqual(len(set(payers)), 10)
        # Loop 1 should now be closed and Loop 2 open
        self.assertIsNotNone(RotationCycle.objects.get(group=self.group, number=1).closed_at)
        self.assertIsNone(RotationCycle.objects.get(group=self.group, number=2).closed_at)

    def test_skipped_one_loop_gives_catchup_and_2_payments_next_loop(self):
        d = date(2026, 1, 5)
        # Member 9 absent for all 9 days of loop 1
        for day in range(9):
            self._run_day(d + timedelta(days=day), skip_indices={9})

        self.members[9].refresh_from_db()
        self.assertEqual(self.members[9].catchup_turns, 1)

        # Day 10: everyone including member 9 returns -> member 9 picked first (catchup)
        _, pick10, _ = self._run_day(d + timedelta(days=9))
        self.assertEqual(pick10.member_id, self.members[9].id)
        self.assertEqual(pick10.kind, PayerPick.Kind.CATCHUP)

        # Finish rest of loop 2 (10 more days) -> member 9 also pays regular turn (total 2 in loop 2)
        loop2_payers = [pick10.member_id]
        for day in range(10, 20):
            _, pick, _ = self._run_day(d + timedelta(days=day))
            loop2_payers.append(pick.member_id)
        self.assertEqual(loop2_payers.count(self.members[9].id), 2)

    def test_skipped_two_loops_gives_catchup_2_and_3_payments(self):
        d = date(2026, 1, 5)
        for day in range(18):
            self._run_day(d + timedelta(days=day), skip_indices={9})

        self.members[9].refresh_from_db()
        self.assertEqual(self.members[9].catchup_turns, 2)

        loop3_payers = []
        for day in range(18, 30):
            _, pick, _ = self._run_day(d + timedelta(days=day))
            loop3_payers.append(pick.member_id)
        self.assertEqual(loop3_payers.count(self.members[9].id), 3)

    def test_partial_attendance_not_penalized_and_excused_no_catchup(self):
        d = date(2026, 1, 5)
        # Excuse member 8 for loop 1
        c1 = get_or_create_active_cycle(self.group)
        CycleMember.objects.filter(cycle=c1, member=self.members[8]).update(excused=True)

        # Member 9 attends day 0, then skips days 1..8
        self._run_day(d, skip_indices={8})
        for day in range(1, 9):
            self._run_day(d + timedelta(days=day), skip_indices={8, 9})

        # Loop 1 must NOT close yet because member 9 attended day 0 and hasn't paid!
        c1.refresh_from_db()
        self.assertIsNone(c1.closed_at)
        self.members[8].refresh_from_db()
        self.assertEqual(self.members[8].catchup_turns, 0)

    def test_mid_loop_joiner_gets_no_catchup(self):
        d = date(2026, 1, 5)
        for day in range(5):
            self._run_day(d + timedelta(days=day))

        late_user = _make_user("Latecomer")
        late_m = Membership.objects.create(group=self.group, user=late_user)
        # Finish loop 1 without latecomer attending
        for day in range(5, 10):
            poll, _ = create_daily_poll(self.group, target_date=d + timedelta(days=day))
            for m in self.members:
                Vote.objects.create(poll=poll, member=m, item=self.item, quantity=1, is_skip=False)
            Vote.objects.create(poll=poll, member=late_m, is_skip=True)
            poll.status = Poll.Status.CLOSED
            poll.save()
            pick_payer_for_poll(poll)

        late_m.refresh_from_db()
        self.assertEqual(late_m.catchup_turns, 0)

    def test_priority_order_and_loop_carried_over(self):
        # Give member 0 catchup=1, member 1 priority_flag=True
        self.members[0].catchup_turns = 1
        self.members[0].save()
        self.members[1].priority_flag = True
        self.members[1].priority_flag_at = timezone.now()
        self.members[1].save()

        d = date(2026, 1, 5)
        _, p1, _ = self._run_day(d)
        self.assertEqual(p1.kind, PayerPick.Kind.CATCHUP)
        self.assertEqual(p1.member_id, self.members[0].id)

        _, p2, _ = self._run_day(d + timedelta(days=1))
        self.assertEqual(p2.kind, PayerPick.Kind.PRIORITY)
        self.assertEqual(p2.member_id, self.members[1].id)

        # Now mark all 9 remaining? Let's test carried_over: only member 1 (already paid) orders
        poll, _ = create_daily_poll(self.group, target_date=d + timedelta(days=2))
        Vote.objects.create(poll=poll, member=self.members[1], item=self.item, quantity=1, is_skip=False)
        poll.status = Poll.Status.CLOSED
        poll.save()
        p3 = pick_payer_for_poll(poll)
        self.assertEqual(p3.kind, PayerPick.Kind.CARRIED_OVER)

    def test_bill_rounding_extras_and_price_snapshot(self):
        d = date(2026, 1, 5)
        poll, _ = create_daily_poll(self.group, target_date=d)
        poll.extra_charge_type = Poll.ExtraChargeType.FLAT
        poll.extra_charge_value = Decimal("10.00")
        poll.save()

        for m in self.members[:3]:
            Vote.objects.create(poll=poll, member=m, item=self.item, quantity=1, is_skip=False)
        poll.status = Poll.Status.CLOSED
        poll.save()
        pick_payer_for_poll(poll)
        bill = generate_bill_for_poll(poll)

        # Total = 3 * 10 + 10 = 40.00; lines must sum to exact total
        line_sum = sum(ln.amount for ln in bill.lines.all())
        self.assertEqual(line_sum, bill.total_amount)

        # Edit item price -> old bill snapshot stays 10.00
        self.item.price = Decimal("25.00")
        self.item.save()
        old_line = bill.lines.first()
        self.assertEqual(old_line.unit_price_snapshot, Decimal("10.00"))

    def test_repick_permissions_mark_absent_and_lock_after_payment(self):
        d = date(2026, 1, 5)
        poll, pick, bill = self._run_day(d)
        old_payer = pick.member

        # Non-admin (member[1]) gets 403 on HTTP repick
        non_admin = self.members[1] if old_payer.id != self.members[1].id else self.members[2]
        c = Client()
        c.force_login(non_admin.user)
        # Ensure poll date is today for HTTP endpoint
        Poll.objects.filter(pk=poll.pk).update(date=timezone.localdate())
        resp = c.post(f"/g/{self.group.code}/poll/repick/", {"mode": "mark_absent"})
        self.assertEqual(resp.status_code, 403)

        # Admin marks absent -> removes order, regenerates bill, sets priority_flag
        new_pick = repick_payer(poll, mode="mark_absent", actor=self.users[0], reason="On leave")
        self.assertNotEqual(new_pick.member_id, old_payer.id)
        old_payer.refresh_from_db()
        self.assertTrue(old_payer.priority_flag)
        self.assertEqual(old_payer.catchup_turns, 0)
        self.assertTrue(Vote.objects.get(poll=poll, member=old_payer).is_skip)

        # Confirm a non-payer payment -> bill locks -> further repick refused
        new_bill = Bill.objects.get(poll=poll)
        other_line = new_bill.lines.exclude(member_id=new_pick.member_id).first()
        other_line.payment.status = Payment.Status.CONFIRMED
        other_line.payment.save()
        new_bill.is_locked = True
        new_bill.save()

        with self.assertRaises(ValueError):
            repick_payer(poll, mode="just_repick", actor=self.users[0])

    def test_poll_idempotency_holidays_and_group_isolation(self):
        self.group.active_weekdays = "0,1,2,3,4"
        self.group.save()
        # Weekend (Saturday) skipped
        sat = date(2026, 1, 3)
        p_sat, created = create_daily_poll(self.group, target_date=sat)
        self.assertIsNone(p_sat)
        self.assertFalse(created)

        # Holiday skipped
        mon = date(2026, 1, 5)
        GroupHoliday.objects.create(group=self.group, date=mon, reason="Holiday")
        p_hol, created = create_daily_poll(self.group, target_date=mon)
        self.assertIsNone(p_hol)

        # Idempotent creation & close
        tue = date(2026, 1, 6)
        p1, c1 = create_daily_poll(self.group, target_date=tue)
        p2, c2 = create_daily_poll(self.group, target_date=tue)
        self.assertTrue(c1)
        self.assertFalse(c2)
        self.assertEqual(p1.id, p2.id)

        Vote.objects.create(poll=p1, member=self.members[0], item=self.item, quantity=1)
        pick1, bill1 = close_poll_and_finalize(p1)
        pick2, bill2 = close_poll_and_finalize(p1)
        self.assertEqual(pick1.id, pick2.id)
        self.assertEqual(bill1.id, bill2.id)

        # Outsider gets 404 on every group URL
        outsider = _make_user("Outsider")
        c = Client()
        c.force_login(outsider)
        for path in [
            f"/g/{self.group.code}/",
            f"/g/{self.group.code}/fairness/",
            f"/g/{self.group.code}/unpaid/",
            f"/g/{self.group.code}/history/",
            f"/g/{self.group.code}/menu/",
            f"/g/{self.group.code}/settings/",
        ]:
            self.assertEqual(c.get(path).status_code, 404)
