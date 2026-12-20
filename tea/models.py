import secrets
from datetime import time
from decimal import Decimal
from django.conf import settings
from django.db import models
from core.utils import generate_room_code


def default_invite_code() -> str:
    return secrets.token_urlsafe(8)


class Group(models.Model):
    code = models.CharField(max_length=12, unique=True, db_index=True, default=generate_room_code)
    name = models.CharField(max_length=80)
    active_weekdays = models.CharField(max_length=20, default="0,1,2,3,4")  # Mon-Fri
    poll_open_time = models.TimeField(default=time(15, 15))
    poll_close_time = models.TimeField(default=time(15, 45))
    default_shop = models.ForeignKey(
        "Shop",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="default_for_groups",
    )
    invite_code = models.CharField(max_length=32, unique=True, default=default_invite_code)
    invite_enabled = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_tea_groups",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.code})"

    @property
    def active_weekday_set(self) -> set[int]:
        out = set()
        for part in self.active_weekdays.split(","):
            part = part.strip()
            if part.isdigit():
                out.add(int(part))
        return out


class Membership(models.Model):
    class Role(models.TextChoices):
        ADMIN = "admin", "Group Admin"
        MEMBER = "member", "Member"

    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tea_memberships")
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.MEMBER)
    active = models.BooleanField(default=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    left_at = models.DateTimeField(null=True, blank=True)
    catchup_turns = models.PositiveIntegerField(default=0)
    catchup_since = models.DateTimeField(null=True, blank=True)
    priority_flag = models.BooleanField(default=False)
    priority_flag_at = models.DateTimeField(null=True, blank=True)
    last_paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ("group", "user")
        ordering = ["joined_at", "id"]

    def __str__(self) -> str:
        return f"{self.display_name} in {self.group.name}"

    @property
    def display_name(self) -> str:
        profile = getattr(self.user, "profile", None)
        if profile and profile.display_name:
            return profile.display_name
        return self.user.get_full_name() or self.user.email or self.user.username


class Shop(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="shops")
    name = models.CharField(max_length=80)
    note = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.group.name})"


class Item(models.Model):
    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name="items")
    name = models.CharField(max_length=80)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self) -> str:
        return f"{self.name} (Rs.{self.price})"


class GroupHoliday(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="holidays")
    date = models.DateField()
    reason = models.CharField(max_length=100, blank=True, default="")
    skipped_manually = models.BooleanField(default=False)

    class Meta:
        unique_together = ("group", "date")
        ordering = ["-date"]


class Poll(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"
        SKIPPED = "skipped", "Skipped"

    class ExtraChargeType(models.TextChoices):
        NONE = "none", "None"
        FLAT = "flat", "Flat (Rs.)"
        PERCENT = "percent", "Percentage (%)"

    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="polls")
    date = models.DateField(db_index=True)
    shop = models.ForeignKey(Shop, on_delete=models.SET_NULL, null=True, blank=True, related_name="polls")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    opens_at = models.DateTimeField()
    closes_at = models.DateTimeField()
    extra_charge_type = models.CharField(
        max_length=16, choices=ExtraChargeType.choices, default=ExtraChargeType.NONE
    )
    extra_charge_value = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    reminder_sent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("group", "date")
        ordering = ["-date", "-created_at"]

    def __str__(self) -> str:
        return f"{self.group.name} - {self.date} ({self.status})"


class Vote(models.Model):
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="votes")
    member = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="votes")
    item = models.ForeignKey(Item, on_delete=models.SET_NULL, null=True, blank=True, related_name="votes")
    quantity = models.PositiveSmallIntegerField(default=1)
    is_skip = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("poll", "member")


class RotationCycle(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="cycles")
    number = models.PositiveIntegerField()
    started_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ("group", "number")
        ordering = ["-number"]

    def __str__(self) -> str:
        return f"{self.group.name} Loop #{self.number}"


class CycleMember(models.Model):
    cycle = models.ForeignKey(RotationCycle, on_delete=models.CASCADE, related_name="cycle_members")
    member = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="cycle_entries")
    attended = models.BooleanField(default=False)
    paid_poll = models.ForeignKey(Poll, on_delete=models.SET_NULL, null=True, blank=True, related_name="paid_cycle_entries")
    excused = models.BooleanField(default=False)

    class Meta:
        unique_together = ("cycle", "member")


class PayerPick(models.Model):
    class Kind(models.TextChoices):
        CATCHUP = "catchup", "Catch-up"
        PRIORITY = "priority", "Priority"
        REGULAR = "regular", "Regular"
        CARRIED_OVER = "carried_over", "Loop carried over"
        MANUAL = "manual", "Manual"

    poll = models.OneToOneField(Poll, on_delete=models.CASCADE, related_name="payer_pick")
    member = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="payer_picks")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    overridden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="payer_overrides"
    )
    reason = models.CharField(max_length=255, blank=True, default="")
    spinner_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Bill(models.Model):
    poll = models.OneToOneField(Poll, on_delete=models.CASCADE, related_name="bill")
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="bills")
    payer = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="fronted_bills")
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    extra_charges_total = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    is_locked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class BillLine(models.Model):
    bill = models.ForeignKey(Bill, on_delete=models.CASCADE, related_name="lines")
    member = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="bill_lines")
    item_name_snapshot = models.CharField(max_length=80)
    unit_price_snapshot = models.DecimalField(max_digits=8, decimal_places=2)
    quantity = models.PositiveSmallIntegerField()
    share_of_extras = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        unique_together = ("bill", "member")


class Payment(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        MARKED_PAID = "marked_paid", "Marked paid by member"
        CONFIRMED = "confirmed", "Confirmed by payer"

    bill_line = models.OneToOneField(BillLine, on_delete=models.CASCADE, related_name="payment")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    method = models.CharField(max_length=16, blank=True, default="")
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="marked_payments"
    )
    marked_at = models.DateTimeField(null=True, blank=True)
    last_reminded_on = models.DateField(null=True, blank=True)


class BillAdjustment(models.Model):
    bill = models.ForeignKey(Bill, on_delete=models.CASCADE, related_name="adjustments")
    member = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="bill_adjustments")
    amount_delta = models.DecimalField(max_digits=8, decimal_places=2)
    reason = models.CharField(max_length=255)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)


class AuditLog(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="audit_logs")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    action = models.CharField(max_length=64)
    detail = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
