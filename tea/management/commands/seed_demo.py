from datetime import time
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from accounts.services import get_or_create_profile
from tea.models import Group, Item, Membership, Shop
from tea.rotation import get_or_create_active_cycle

User = get_user_model()


class Command(BaseCommand):
    help = "Seed a demo group '4pm Tea' with 10 members, a shop, and 5 items."

    def handle(self, *args, **options):
        names = [
            "Aarav", "Bhavna", "Chirag", "Diya", "Eshan",
            "Farah", "Gaurav", "Hina", "Ishan", "Jaya",
        ]
        users = []
        for idx, name in enumerate(names):
            email = f"{name.lower()}@chairound.local"
            user, created = User.objects.get_or_create(
                username=name.lower(),
                defaults={"email": email},
            )
            if created:
                user.set_unusable_password()
                user.save()
            profile = get_or_create_profile(user)
            profile.display_name = name
            profile.upi_id = f"{name.lower()}@okaxis"
            profile.onboarded = True
            profile.save()
            users.append(user)

        group, _ = Group.objects.get_or_create(
            name="4pm Tea",
            defaults={
                "active_weekdays": "0,1,2,3,4",
                "poll_open_time": time(15, 15),
                "poll_close_time": time(15, 45),
                "created_by": users[0],
            },
        )
        for idx, u in enumerate(users):
            Membership.objects.get_or_create(
                group=group,
                user=u,
                defaults={
                    "role": Membership.Role.ADMIN if idx == 0 else Membership.Role.MEMBER,
                    "active": True,
                },
            )

        shop, _ = Shop.objects.get_or_create(group=group, name="Raju Chai Stall", defaults={"note": "Near main gate"})
        if not group.default_shop:
            group.default_shop = shop
            group.save(update_fields=["default_shop"])

        items_data = [
            ("Chai", Decimal("10.00")),
            ("Black tea", Decimal("12.00")),
            ("Masala Chai", Decimal("15.00")),
            ("Filter Coffee", Decimal("20.00")),
            ("Samosa", Decimal("15.00")),
        ]
        for item_name, price in items_data:
            Item.objects.get_or_create(shop=shop, name=item_name, defaults={"price": price, "active": True})

        get_or_create_active_cycle(group)
        self.stdout.write(self.style.SUCCESS(f"Seeded group '{group.name}' ({group.code}) with 10 members and 5 items."))
