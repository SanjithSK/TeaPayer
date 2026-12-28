import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from core.email_service import queue_email
from core.utils import is_rate_limited
from .models import LoginCode, UserProfile

User = get_user_model()

UPI_RE = re.compile(r"^[a-zA-Z0-9.\-_]{2,256}@[a-zA-Z0-9]{2,64}$")


def validate_upi_id(raw_upi: str) -> str:
    upi = (raw_upi or "").strip().lower()
    if not upi:
        return ""
    if not UPI_RE.match(upi):
        raise ValueError("Invalid UPI ID format (expected e.g. name@okaxis).")
    return upi


def get_or_create_profile(user) -> UserProfile:
    profile, _ = UserProfile.objects.get_or_create(
        user=user,
        defaults={
            "display_name": user.get_full_name() or (user.email.split("@")[0] if user.email else user.username),
        },
    )
    return profile


def hash_login_code(email: str, code: str) -> str:
    payload = f"{email.lower().strip()}:{code.strip()}:{settings.SECRET_KEY}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def create_and_send_login_code(email: str, client_ip: str = "") -> str:
    """
    Generate a 6-digit single-use login code valid for 10 minutes.
    Rate-limited per email (5 per 15 min) and per IP (10 per 15 min).
    """
    norm_email = email.lower().strip()
    if is_rate_limited(f"otp_email:{norm_email}", limit=5, window_seconds=900):
        raise ValueError("Too many code requests for this email. Please wait 15 minutes.")
    if client_ip and is_rate_limited(f"otp_ip:{client_ip}", limit=10, window_seconds=900):
        raise ValueError("Too many code requests from this IP. Please wait 15 minutes.")

    # Invalidate previous unused codes for this email
    LoginCode.objects.filter(email=norm_email, used=False).update(used=True)

    code = f"{secrets.randbelow(1_000_000):06d}"
    LoginCode.objects.create(
        email=norm_email,
        code_hash=hash_login_code(norm_email, code),
        expires_at=timezone.now() + timedelta(minutes=10),
    )

    queue_email(
        norm_email,
        "Your ChaiRound sign-in code",
        f"Your 6-digit ChaiRound sign-in code is: {code}\n\nThis code expires in 10 minutes and can only be used once.",
        email_type="otp",
        otp_code=code,
    )
    return code


def verify_login_code(email: str, code: str) -> tuple[bool, str]:
    """
    Verify a 6-digit login code.
    Enforces expiry (10 min), single-use, and max 5 attempts.
    """
    norm_email = email.lower().strip()
    clean_code = (code or "").strip()

    with transaction.atomic():
        record = (
            LoginCode.objects.select_for_update()
            .filter(email=norm_email, used=False)
            .order_by("-created_at")
            .first()
        )
        if not record:
            return False, "No active code found. Please request a new code."

        if timezone.now() > record.expires_at:
            record.used = True
            record.save(update_fields=["used"])
            return False, "This code has expired. Please request a new one."

        if record.attempts >= 5:
            record.used = True
            record.save(update_fields=["used"])
            return False, "Too many failed attempts. Please request a new code."

        expected_hash = hash_login_code(norm_email, clean_code)
        if not hmac.compare_digest(record.code_hash, expected_hash):
            record.attempts += 1
            if record.attempts >= 5:
                record.used = True
            record.save(update_fields=["attempts", "used"])
            remaining = max(5 - record.attempts, 0)
            if remaining == 0:
                return False, "Too many failed attempts. Please request a new code."
            return False, f"Incorrect code. {remaining} attempt(s) left."

        record.used = True
        record.save(update_fields=["used"])
        return True, ""


def get_or_create_user_by_email(email: str):
    norm_email = email.lower().strip()
    user = User.objects.filter(email__iexact=norm_email).first()
    if user:
        return user
    base_username = re.sub(r"[^a-zA-Z0-9_]", "_", norm_email.split("@")[0])[:24] or "chai"
    username = f"{base_username}_{secrets.token_hex(3)}"
    user = User.objects.create_user(username=username, email=norm_email, password=None)
    user.set_unusable_password()
    user.save()
    get_or_create_profile(user)
    return user


def anonymize_and_delete_account(user) -> None:
    """
    Anonymize the user's personal details while preserving group billing & rotation history.
    """
    with transaction.atomic():
        profile = get_or_create_profile(user)
        profile.display_name = "Deleted user"
        profile.upi_id = ""
        profile.email_poll_opened = False
        profile.email_poll_reminder = False
        profile.email_payer_picked = False
        profile.email_bill_reminder = False
        profile.is_deleted = True
        profile.save()

        user.first_name = ""
        user.last_name = ""
        user.email = f"deleted_{user.id}@deleted.invalid"
        user.username = f"deleted_{user.id}_{secrets.token_hex(4)}"
        user.is_active = False
        user.set_unusable_password()
        user.save()
