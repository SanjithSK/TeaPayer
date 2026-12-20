import random
from datetime import date, timedelta
from decimal import Decimal
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone
from tea.billing import generate_bill_for_poll
from tea.models import Bill, Group, Membership, Poll, RotationCycle, Vote
from tea.poll_service import create_daily_poll
from tea.rotation import pick_payer_for_poll


class Command(BaseCommand):
    help = "Simulate N days of ChaiRound polls, random absences, rotation loops, and bills."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=60, help="Number of working days to simulate.")

    def handle(self, *args, **options):
        days = options["days"]
        group = Group.objects.filter(name="4pm Tea").first()
        if not group:
            call_command("seed_demo")
            group = Group.objects.get(name="4pm Tea")

        # Reset simulation state cleanly for this group
        group.polls.all().delete()
        group.cycles.all().delete()
        group.memberships.update(catchup_turns=0, catchup_since=None, priority_flag=False, priority_flag_at=None, last_paid_at=None)

        members = list(group.memberships.filter(active=True).select_related("user__profile").order_by("joined_at"))
        items = list(group.default_shop.items.filter(active=True))
        rng = random.Random(42)

        # Force member[9] (Jaya) to be absent for the first 12 days to demonstrate whole-loop catch-up
        sim_date = date(2026, 1, 5)  # Monday
        simulated = 0
        while simulated < days:
            if sim_date.weekday() in group.active_weekday_set:
                poll, _ = create_daily_poll(group, target_date=sim_date)
                if poll:
                    for idx, m in enumerate(members):
                        if idx == 9 and simulated < 12:
                            Vote.objects.create(poll=poll, member=m, is_skip=True)
                        elif rng.random() < 0.15:
                            Vote.objects.create(poll=poll, member=m, is_skip=True)
                        else:
                            Vote.objects.create(
                                poll=poll,
                                member=m,
                                item=rng.choice(items),
                                quantity=rng.choice([1, 1, 1, 2]),
                                is_skip=False,
                            )
                    poll.status = Poll.Status.CLOSED
                    poll.save(update_fields=["status"])
                    pick_payer_for_poll(poll)
                    generate_bill_for_poll(poll)
                    simulated += 1
            sim_date += timedelta(days=1)

        self.stdout.write(self.style.SUCCESS(f"\nSimulated {simulated} working days for '{group.name}':\n"))
        for cycle in group.cycles.order_by("number"):
            status = "CLOSED" if cycle.closed_at else "OPEN"
            self.stdout.write(f"=== Loop #{cycle.number} ({status}) ===")
            for cm in cycle.cycle_members.select_related("member__user__profile").order_by("member__joined_at"):
                paid = f"Paid ({cm.paid_poll.date})" if cm.paid_poll else "Pending"
                self.stdout.write(f"  {cm.member.display_name:10s} | attended={str(cm.attended):5s} | {paid}")

        self.stdout.write("\n=== Final Member Catch-up & Totals ===")
        for m in group.memberships.filter(active=True).select_related("user__profile").order_by("joined_at"):
            bills = Bill.objects.filter(group=group, payer=m)
            total = sum((b.total_amount for b in bills), Decimal("0.00"))
            self.stdout.write(
                f"  {m.display_name:10s} | times_paid={bills.count():2d} | fronted=Rs.{total:7.2f} | catchup_turns={m.catchup_turns}"
            )
