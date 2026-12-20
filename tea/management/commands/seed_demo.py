import random
from datetime import date, time, timedelta
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from accounts.services import get_or_create_profile
from tea.billing import generate_bill_for_poll
from tea.models import Group, Item, Membership, Poll, PollSchedule, Shop, Vote
from tea.poll_service import create_poll_for_schedule
from tea.rotation import get_or_create_active_cycle, pick_payer_for_poll

User = get_user_model()


class Command(BaseCommand):
    help = "Seed 3 common shops, 30 users, 2 groups with schedules & private items, and 60 days of polls & bills."

    def handle(self, *args, **options):
        # 1. 3 Common Shops with products
        common_catalog = [
            ("Raju Chai Stall", "Tech Park Gate", [
                ("Chai", Item.Category.TEA, Decimal("10.00")),
                ("Masala Chai", Item.Category.TEA, Decimal("15.00")),
                ("Samosa", Item.Category.SNACKS, Decimal("15.00")),
            ]),
            ("Madras Filter Coffee", "Main Road", [
                ("Filter Coffee", Item.Category.COFFEE, Decimal("20.00")),
                ("Black Coffee", Item.Category.COFFEE, Decimal("18.00")),
                ("Vada", Item.Category.SNACKS, Decimal("15.00")),
            ]),
            ("Green Leaf Cafe", "Food Court", [
                ("Green Tea", Item.Category.TEA, Decimal("20.00")),
                ("Lemon Tea", Item.Category.TEA, Decimal("15.00")),
                ("Bun Maskaa", Item.Category.SNACKS, Decimal("25.00")),
            ]),
        ]
        common_shops = []
        for s_name, area, items in common_catalog:
            sh, _ = Shop.objects.get_or_create(group=None, name=s_name, defaults={"city_area": area, "active": True})
            common_shops.append(sh)
            for i_name, cat, price in items:
                Item.objects.get_or_create(shop=sh, group=None, name=i_name, defaults={"category": cat, "price": price, "active": True})

        # 2. 30 Users
        users = []
        for i in range(1, 31):
            uname = f"member{i:02d}"
            u, created = User.objects.get_or_create(
                username=uname, defaults={"email": f"{uname}@chairound.local"}
            )
            if created:
                u.set_unusable_password()
                u.save()
            prof = get_or_create_profile(u)
            prof.display_name = f"Member {i:02d}"
            prof.upi_id = f"{uname}@okaxis"
            prof.onboarded = True
            prof.save()
            users.append(u)

        # 3. 2 Groups with different schedules & private items
        g1, _ = Group.objects.get_or_create(
            name="4pm Tea",
            defaults={"default_shop": common_shops[0], "rotation_scope": Group.RotationScope.SHARED, "created_by": users[0]},
        )
        g2, _ = Group.objects.get_or_create(
            name="Morning Brew",
            defaults={"default_shop": common_shops[1], "rotation_scope": Group.RotationScope.SEPARATE, "created_by": users[15]},
        )

        for idx, u in enumerate(users[:15]):
            Membership.objects.get_or_create(
                group=g1, user=u, defaults={"role": Membership.Role.ADMIN if idx == 0 else Membership.Role.MEMBER}
            )
        for idx, u in enumerate(users[15:]):
            Membership.objects.get_or_create(
                group=g2, user=u, defaults={"role": Membership.Role.ADMIN if idx == 0 else Membership.Role.MEMBER}
            )

        # Private shop + private items
        priv_shop1, _ = Shop.objects.get_or_create(group=g1, name="4pm Secret Tapri")
        Item.objects.get_or_create(shop=priv_shop1, group=g1, name="Special Adrak Chai", defaults={"category": Item.Category.TEA, "price": Decimal("14.00")})
        priv_shop2, _ = Shop.objects.get_or_create(group=g2, name="Desk Pantry")
        Item.objects.get_or_create(shop=priv_shop2, group=g2, name="Cold Brew", defaults={"category": Item.Category.COFFEE, "price": Decimal("40.00")})

        s1_morn, _ = PollSchedule.objects.get_or_create(
            group=g1, name="Morning tea", defaults={"open_time": time(9, 30), "close_time": time(10, 0), "default_shop": common_shops[0]}
        )
        s1_eve, _ = PollSchedule.objects.get_or_create(
            group=g1, name="Evening tea", defaults={"open_time": time(15, 15), "close_time": time(15, 45), "default_shop": common_shops[0]}
        )
        s2_morn, _ = PollSchedule.objects.get_or_create(
            group=g2, name="Morning coffee", defaults={"open_time": time(10, 0), "close_time": time(10, 30), "default_shop": common_shops[1]}
        )

        # 4. Simulate 60 days of polls and bills
        rng = random.Random(123)
        start_d = date(2026, 1, 5)
        for g, scheds in [(g1, [s1_morn, s1_eve]), (g2, [s2_morn])]:
            get_or_create_active_cycle(g)
            members = list(g.memberships.filter(active=True))
            days_done = 0
            cur_d = start_d
            while days_done < 60:
                if cur_d.weekday() < 5:
                    for sched in scheds:
                        poll, created = create_poll_for_schedule(sched, target_date=cur_d)
                        if poll and created:
                            items = list(Item.objects.visible_to(g).filter(shop=poll.shop))
                            for m in members:
                                if rng.random() < 0.2:
                                    Vote.objects.create(poll=poll, member=m, is_skip=True)
                                elif items:
                                    Vote.objects.create(poll=poll, member=m, item=rng.choice(items), quantity=1, is_skip=False)
                            poll.status = Poll.Status.CLOSED
                            poll.save(update_fields=["status"])
                            pick_payer_for_poll(poll)
                            generate_bill_for_poll(poll)
                    days_done += 1
                cur_d += timedelta(days=1)

        self.stdout.write(self.style.SUCCESS("Seeded 3 common shops, 30 users, 2 groups, and 60 days of polls & bills."))
        self.stdout.write("Tip: Run `python manage.py createsuperuser` to access /dashboard/, or log in as member01@chairound.local.")
