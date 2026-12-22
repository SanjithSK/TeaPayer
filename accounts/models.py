from django.conf import settings
from django.db import models


class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    display_name = models.CharField(max_length=50, blank=True, default="")
    upi_id = models.CharField(max_length=100, blank=True, default="")
    auth_method = models.CharField(max_length=20, default="email_code")  # email_code or google
    onboarded = models.BooleanField(default=False)
    email_poll_opened = models.BooleanField(default=True)
    email_poll_reminder = models.BooleanField(default=True)
    email_payer_picked = models.BooleanField(default=True)
    email_bill_reminder = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)
    avatar_256 = models.CharField(max_length=255, blank=True, default="")
    avatar_96 = models.CharField(max_length=255, blank=True, default="")
    google_avatar_url = models.URLField(max_length=500, blank=True, default="")
    avatar_version = models.PositiveIntegerField(default=1)

    def __str__(self) -> str:
        return self.display_name or self.user.email or self.user.username

    @property
    def name(self) -> str:
        return self.display_name or self.user.get_full_name() or self.user.email or self.user.username

    def get_avatar_payload(self) -> dict:
        from core.images import initials_colors_for, media_url_with_version
        bg, fg = initials_colors_for(self.user_id)
        url_96 = media_url_with_version(self.avatar_96, self.avatar_version) or self.google_avatar_url
        url_256 = media_url_with_version(self.avatar_256, self.avatar_version) or self.google_avatar_url
        return {
            "avatar_url": url_96,
            "avatar_url_256": url_256,
            "initials": (self.name or "C").strip()[:1].upper(),
            "avatar_bg": bg,
            "avatar_fg": fg,
        }


class LoginCode(models.Model):
    email = models.EmailField(db_index=True)
    code_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"LoginCode({self.email}, used={self.used})"
