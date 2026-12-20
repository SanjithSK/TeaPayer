from django.db import models


class Visit(models.Model):
    class DeviceType(models.TextChoices):
        MOBILE = "mobile", "Mobile"
        TABLET = "tablet", "Tablet"
        DESKTOP = "desktop", "Desktop"

    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    path = models.CharField(max_length=255)
    referrer_domain = models.CharField(max_length=255, blank=True, default="")
    session_key = models.CharField(max_length=64, blank=True, default="")
    visitor_id = models.UUIDField(db_index=True)
    device_type = models.CharField(max_length=16, choices=DeviceType.choices, default=DeviceType.DESKTOP)
    browser = models.CharField(max_length=64, blank=True, default="")
    os = models.CharField(max_length=64, blank=True, default="")
    country = models.CharField(max_length=100, blank=True, default="")
    city = models.CharField(max_length=100, blank=True, default="")
    ip_hash = models.CharField(max_length=64, db_index=True)
    utm_source = models.CharField(max_length=100, blank=True, default="")
    utm_medium = models.CharField(max_length=100, blank=True, default="")
    utm_campaign = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["timestamp", "visitor_id"]),
        ]

    def __str__(self) -> str:
        return f"{self.path} ({self.timestamp:%Y-%m-%d %H:%M})"


class Event(models.Model):
    class Name(models.TextChoices):
        ROOM_CREATED = "room_created", "Room Created"
        ROOM_JOINED = "room_joined", "Room Joined"
        OPTION_ADDED = "option_added", "Option Added"
        VOTE_CAST = "vote_cast", "Vote Cast"
        SPINNER_TRIGGERED = "spinner_triggered", "Spinner Triggered"
        RESULT_SHOWN = "result_shown", "Result Shown"
        SHARE_LINK_COPIED = "share_link_copied", "Share Link Copied"

    name = models.CharField(max_length=32, choices=Name.choices, db_index=True)
    room_code = models.CharField(max_length=12, blank=True, default="", db_index=True)
    visitor_id = models.UUIDField(null=True, blank=True, db_index=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["name", "timestamp"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.room_code or '-'})"


class DailyStats(models.Model):
    date = models.DateField(unique=True, db_index=True)
    visits = models.PositiveIntegerField(default=0)
    unique_visitors = models.PositiveIntegerField(default=0)
    rooms_created = models.PositiveIntegerField(default=0)
    votes = models.PositiveIntegerField(default=0)
    spins = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-date"]
        verbose_name_plural = "Daily stats"

    def __str__(self) -> str:
        return f"{self.date}: {self.visits} visits"



class Announcement(models.Model):
    title = models.CharField(max_length=120)
    message = models.TextField()
    start_date = models.DateField()
    end_date = models.DateField()
    target_all = models.BooleanField(default=True)
    target_groups = models.ManyToManyField("tea.Group", blank=True, related_name="announcements")
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class SiteConfig(models.Model):
    site_name = models.CharField(max_length=60, default="ChaiRound")
    morning_open_time = models.TimeField(default="09:30")
    morning_close_time = models.TimeField(default="10:00")
    evening_open_time = models.TimeField(default="15:15")
    evening_close_time = models.TimeField(default="15:45")
    max_schedules_per_group = models.PositiveSmallIntegerField(default=5)
    max_groups_per_user = models.PositiveSmallIntegerField(default=10)
    signups_open = models.BooleanField(default=True)
    maintenance_mode = models.BooleanField(default=False)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class EmailLog(models.Model):
    email_type = models.CharField(max_length=32, default="other", db_index=True)
    recipient = models.EmailField()
    status = models.CharField(max_length=16, default="sent", db_index=True)
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]


class SuperadminAuditLog(models.Model):
    actor = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True)
    action = models.CharField(max_length=64, db_index=True)
    target_type = models.CharField(max_length=40, blank=True, default="")
    target_id = models.CharField(max_length=64, blank=True, default="")
    detail = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
