import secrets
from datetime import time
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from core.utils import generate_room_code


def default_invite_code() -> str:
    return secrets.token_urlsafe(8)


class Group(models.Model):
    class RotationScope(models.TextChoices):
        SHARED = "shared", "Shared across schedules"
        SEPARATE = "separate", "Separate loop per schedule"

    code = models.CharField(max_length=12, unique=True, db_index=True, default=generate_room_code)
    name = models.CharField(max_length=80)
    active_weekdays = models.CharField(max_length=20, default="0,1,2,3,4")
    poll_open_time = models.TimeField(default=time(15, 15))
    poll_close_time = models.TimeField(default=time(15, 45))
    rotation_scope = models.CharField(
        max_length=16, choices=RotationScope.choices, default=RotationScope.SHARED
    )
    default_shop = models.ForeignKey(
        "Shop",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="default_for_groups",
    )
    invite_code = models.CharField(max_length=32, unique=True, default=default_invite_code)
    invite_enabled = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    rotation_reset_at = models.DateTimeField(null=True, blank=True)
    image_256 = models.CharField(max_length=255, blank=True, default="")
    image_96 = models.CharField(max_length=255, blank=True, default="")
    image_version = models.PositiveIntegerField(default=1)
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
        return {int(p.strip()) for p in self.active_weekdays.split(",") if p.strip().isdigit()}

    def get_image_payload(self) -> dict:
        from core.images import media_url_with_version
        return {
            "image_url": media_url_with_version(self.image_96, self.image_version),
            "image_url_256": media_url_with_version(self.image_256, self.image_version),
        }


class Membership(models.Model):
    class Role(models.TextChoices):
        ADMIN = "admin", "Group admin"
        OWNER = "owner", "Group admin (legacy)"
        MEMBER = "member", "Member"

    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tea_memberships")
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.MEMBER)

    @property
    def is_owner(self) -> bool:
        return self.role in (self.Role.ADMIN, self.Role.OWNER)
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


class ShopManager(models.Manager):
    def visible_to(self, group: Group, include_inactive: bool = False):
        qs = self.filter(Q(group__isnull=True) | Q(group=group), is_deleted=False)
        if not include_inactive:
            qs = qs.filter(active=True)
        return qs


class Shop(models.Model):
    group = models.ForeignKey(
        Group, on_delete=models.CASCADE, null=True, blank=True, related_name="shops"
    )
    name = models.CharField(max_length=80)
    city_area = models.CharField(max_length=100, blank=True, default="")
    note = models.CharField(max_length=200, blank=True, default="")
    logo = models.CharField(max_length=255, blank=True, default="")
    active = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ShopManager()

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        scope = self.group.name if self.group else "Common"
        return f"{self.name} ({scope})"

    @property
    def is_common(self) -> bool:
        return self.group_id is None


class ItemManager(models.Manager):
    def visible_to(self, group: Group, include_inactive: bool = False):
        qs = self.filter(
            Q(group__isnull=True) | Q(group=group),
            poll__isnull=True,
            is_deleted=False,
        )
        if not include_inactive:
            qs = qs.filter(active=True)
        return qs


class Item(models.Model):
    class Category(models.TextChoices):
        TEA = "tea", "Tea"
        COFFEE = "coffee", "Coffee"
        BEVERAGE = "beverage", "Beverage"
        SNACKS = "snacks", "Snacks"
        OTHER = "other", "Other"

    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name="items")
    group = models.ForeignKey(
        Group, on_delete=models.CASCADE, null=True, blank=True, related_name="items"
    )
    poll = models.ForeignKey(
        "Poll", on_delete=models.CASCADE, null=True, blank=True, related_name="poll_items"
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="added_poll_items",
    )
    name = models.CharField(max_length=80)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.TEA)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    image = models.CharField(max_length=255, blank=True, default="")
    active = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)

    objects = ItemManager()

    class Meta:
        ordering = ["name", "id"]

    def clean(self):
        super().clean()
        if self.shop_id:
            if self.group_id is None and self.shop.group_id is not None:
                raise ValidationError("A common item can only sit under a common shop.")
            if (
                self.group_id is not None
                and self.shop.group_id is not None
                and self.group_id != self.shop.group_id
            ):
                raise ValidationError("An item cannot reference another group's shop.")

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.name} (Rs.{self.price})"

    @property
    def is_common(self) -> bool:
        return self.group_id is None

    @property
    def has_sugar_option(self) -> bool:
        return self.category in (self.Category.TEA, self.Category.COFFEE, self.Category.BEVERAGE)


BEVERAGE_CATEGORIES = (Item.Category.TEA, Item.Category.COFFEE, Item.Category.BEVERAGE)


class GroupHiddenShop(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="hidden_shops")
    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name="hidden_in_groups")

    class Meta:
        unique_together = ("group", "shop")


class GroupIncludedShop(models.Model):
    """Common (superadmin) shops that a group has opted in to include in its polls."""
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="included_common_shops")
    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name="included_in_groups")

    class Meta:
        unique_together = ("group", "shop")


class GroupHiddenItem(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="hidden_items")
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="hidden_in_groups")

    class Meta:
        unique_together = ("group", "item")


class GroupItemPrice(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="item_prices")
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="group_prices")
    price = models.DecimalField(max_digits=8, decimal_places=2)

    class Meta:
        unique_together = ("group", "item")


class CatalogSuggestion(models.Model):
    class Kind(models.TextChoices):
        SHOP = "shop", "Shop"
        ITEM = "item", "Product"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="catalog_suggestions")
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="catalog_suggestions"
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    source_shop = models.ForeignKey(Shop, on_delete=models.SET_NULL, null=True, blank=True)
    source_item = models.ForeignKey(Item, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=80)
    category = models.CharField(max_length=20, choices=Item.Category.choices, default=Item.Category.TEA)
    price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    note = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    admin_reason = models.CharField(max_length=255, blank=True, default="")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_suggestions"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class PollSchedule(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="schedules")
    name = models.CharField(max_length=60)
    active = models.BooleanField(default=True)
    weekdays = models.CharField(max_length=20, default="0,1,2,3,4")
    open_time = models.TimeField(default=time(15, 15))
    close_time = models.TimeField(default=time(16, 15))
    auto_close_minutes = models.PositiveSmallIntegerField(default=60)
    reminder_minutes = models.PositiveSmallIntegerField(default=10)
    default_shop = models.ForeignKey(
        Shop, on_delete=models.SET_NULL, null=True, blank=True, related_name="schedules"
    )
    allowed_items = models.ManyToManyField(Item, blank=True, related_name="allowed_in_schedules")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["open_time", "id"]

    def __str__(self) -> str:
        return f"{self.group.name} · {self.name}"

    @property
    def weekday_set(self) -> set[int]:
        return {int(p.strip()) for p in self.weekdays.split(",") if p.strip().isdigit()}


class GroupHoliday(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="holidays")
    schedule = models.ForeignKey(
        PollSchedule, on_delete=models.CASCADE, null=True, blank=True, related_name="holidays"
    )
    date = models.DateField()
    reason = models.CharField(max_length=100, blank=True, default="")
    skipped_manually = models.BooleanField(default=False)

    class Meta:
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
    schedule = models.ForeignKey(
        PollSchedule, on_delete=models.SET_NULL, null=True, blank=True, related_name="polls"
    )
    date = models.DateField(db_index=True)
    class Kind(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        MANUAL = "manual", "Manual"

    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.SCHEDULED)
    title = models.CharField(max_length=80, blank=True, default="")
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="started_polls"
    )
    counts_toward_rotation = models.BooleanField(default=True)
    manual_shop_ids = models.JSONField(default=list, blank=True)
    manual_item_ids = models.JSONField(default=list, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="deleted_polls"
    )
    delete_reason = models.CharField(max_length=255, blank=True, default="")

    shop = models.ForeignKey(Shop, on_delete=models.SET_NULL, null=True, blank=True, related_name="polls")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    opens_at = models.DateTimeField()
    closes_at = models.DateTimeField()
    auto_close_at = models.DateTimeField(null=True, blank=True)
    extra_charge_type = models.CharField(
        max_length=16, choices=ExtraChargeType.choices, default=ExtraChargeType.NONE
    )
    extra_charge_value = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    reminder_sent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("schedule", "date")
        ordering = ["-date", "-opens_at", "-created_at"]

    def __str__(self) -> str:
        label = self.title or (self.schedule.name if self.schedule else self.group.name)
        return f"{label}, {self.date:%d %b}"

    @property
    def display_title(self) -> str:
        if self.title:
            return f"{self.title}, {self.date:%d %b}"
        label = self.schedule.name if self.schedule else "Daily tea"
        return f"{label}, {self.date:%d %b}"


class Vote(models.Model):
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="votes")
    member = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="votes")
    item = models.ForeignKey(Item, on_delete=models.SET_NULL, null=True, blank=True, related_name="votes")
    quantity = models.PositiveSmallIntegerField(default=1)
    is_skip = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("poll", "member")

    def get_order_items(self) -> list[tuple["Item", int]]:
        if self.is_skip:
            return []
        vis = list(self.vote_items.select_related("item").order_by("id"))
        if vis:
            return [(vi.item, vi.quantity) for vi in vis if vi.item_id]
        if self.item_id:
            return [(self.item, self.quantity)]
        return []

    def get_order_entries(self) -> list[tuple["Item", int, int]]:
        """Return (item, quantity, without_sugar_qty) tuples for display & restaurant summary."""
        if self.is_skip:
            return []
        vis = list(self.vote_items.select_related("item").order_by("id"))
        if vis:
            out = []
            for vi in vis:
                if vi.item_id:
                    ns = max(0, min(vi.quantity, vi.without_sugar_qty or 0))
                    out.append((vi.item, vi.quantity, ns))
            return out
        if self.item_id:
            return [(self.item, self.quantity, 0)]
        return []


class VoteItem(models.Model):
    class SugarOption(models.TextChoices):
        WITHOUT = "without", "Without sugar"
        WITH = "with", "With sugar"

    vote = models.ForeignKey(Vote, on_delete=models.CASCADE, related_name="vote_items")
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="vote_items")
    quantity = models.PositiveSmallIntegerField(default=1)
    sugar_option = models.CharField(max_length=16, choices=SugarOption.choices, default=SugarOption.WITH)
    without_sugar_qty = models.PositiveSmallIntegerField(default=0)

    class Meta:
        unique_together = ("vote", "item")


class CustomOrderItem(models.Model):
    """One-time off-menu item typed by a member for a specific poll (price optional until updated)."""
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="custom_items")
    member = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="custom_order_items")
    name = models.CharField(max_length=80)
    quantity = models.PositiveSmallIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        price_str = f"Rs.{self.unit_price}" if self.unit_price is not None else "price TBD"
        return f"{self.name} × {self.quantity} ({price_str})"


class RotationCycle(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="cycles")
    schedule = models.ForeignKey(
        PollSchedule, on_delete=models.SET_NULL, null=True, blank=True, related_name="cycles"
    )
    number = models.PositiveIntegerField()
    started_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-number"]

    def __str__(self) -> str:
        scope = self.schedule.name if self.schedule else "Shared"
        return f"{self.group.name} ({scope}) Loop #{self.number}"


class CycleMember(models.Model):
    cycle = models.ForeignKey(RotationCycle, on_delete=models.CASCADE, related_name="cycle_members")
    member = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="cycle_entries")
    attended = models.BooleanField(default=False)
    paid_poll = models.ForeignKey(Poll, on_delete=models.SET_NULL, null=True, blank=True, related_name="paid_cycle_entries")
    paid_offline = models.BooleanField(default=False)
    paid_offline_date = models.DateField(null=True, blank=True)
    paid_offline_note = models.CharField(max_length=120, blank=True, default="")
    excused = models.BooleanField(default=False)

    class Meta:
        unique_together = ("cycle", "member")

    @property
    def has_paid(self) -> bool:
        return self.paid_poll_id is not None or self.paid_offline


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
    item_name_snapshot = models.CharField(max_length=120)
    unit_price_snapshot = models.DecimalField(max_digits=8, decimal_places=2)
    quantity = models.PositiveSmallIntegerField()
    share_of_extras = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    has_unpriced_items = models.BooleanField(default=False)

    class Meta:
        unique_together = ("bill", "member")


class Payment(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        REQUESTED = "requested", "Says paid"
        MARKED_PAID = "marked_paid", "Says paid"
        CONFIRMED = "confirmed", "Paid"

    bill_line = models.OneToOneField(BillLine, on_delete=models.CASCADE, related_name="payment")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    method = models.CharField(max_length=16, blank=True, default="")
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="marked_payments"
    )
    marked_at = models.DateTimeField(null=True, blank=True)
    requested_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="confirmed_payments"
    )
    payer_note = models.CharField(max_length=255, blank=True, default="")
    last_reminded_on = models.DateField(null=True, blank=True)


class BillLineEvent(models.Model):
    bill_line = models.ForeignKey(BillLine, on_delete=models.CASCADE, related_name="events")
    event_type = models.CharField(max_length=32)  # requested, cancelled, confirmed, marked_paid, not_received, undone, adjusted
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    note = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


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
