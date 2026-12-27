import logging
import re
from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone

logger = logging.getLogger(__name__)

_OTP_RE = re.compile(r"\b(\d{6})\b")
_URL_RE = re.compile(r"(https?://[^\s<>]+)")

_BADGE_MAP = {
    "otp": ("Sign-in code", "#FFF0E6", "#B84714"),
    "poll": ("Tea poll", "#E6F4EE", "#1F5E43"),
    "reminder": ("Reminder", "#FEF3D6", "#7A5200"),
    "payer": ("Today's payer", "#FFF0E6", "#B84714"),
    "bill": ("Payment", "#F3EBE1", "#5A361D"),
    "invite": ("Invitation", "#E6F4EE", "#1F5E43"),
    "other": ("Notification", "#F3EBE1", "#5A361D"),
}

_CTA_MAP = {
    "poll": ("Open poll →", "#2F7D5B", "#FFF8EC"),
    "reminder": ("Vote now →", "#E2672B", "#2B1A10"),
    "payer": ("View bill & orders →", "#E2672B", "#2B1A10"),
    "bill": ("Pay now →", "#2F7D5B", "#FFF8EC"),
    "invite": ("Join group →", "#2F7D5B", "#FFF8EC"),
    "other": ("Open ChaiRound →", "#7A4A2B", "#FFF8EC"),
}


def _daily_email_counter_key() -> str:
    return f"email_sent_count:{timezone.localdate().isoformat()}"


def can_send_email() -> bool:
    cap = getattr(settings, "EMAIL_DAILY_CAP", 200)
    count = cache.get(_daily_email_counter_key(), 0)
    return count < cap


def increment_email_counter() -> None:
    key = _daily_email_counter_key()
    count = cache.get(key, 0)
    cache.set(key, count + 1, timeout=60 * 60 * 26)


def render_email_html(
    subject: str,
    body: str,
    email_type: str = "other",
    otp_code: str | None = None,
    cta_url: str | None = None,
    cta_label: str | None = None,
) -> str:
    """Render a branded ChaiRound HTML email from plain text + optional structured fields."""
    eff_type = email_type if email_type in _BADGE_MAP else "other"

    # Auto-detect OTP code if this is an OTP email or subject mentions sign-in code
    if not otp_code and (eff_type == "otp" or "sign-in code" in subject.lower()):
        eff_type = "otp"
        m = _OTP_RE.search(body or "")
        if m:
            otp_code = m.group(1)

    # Auto-detect first link as the primary CTA button
    if not cta_url and eff_type != "otp":
        um = _URL_RE.search(body or "")
        if um:
            cta_url = um.group(1).rstrip(".,)")

    badge_label, badge_bg, badge_fg = _BADGE_MAP[eff_type]
    default_cta_label, cta_bg, cta_fg = _CTA_MAP.get(eff_type, _CTA_MAP["other"])

    headline = re.sub(r"^ChaiRound:\s*", "", subject or "").strip() or "ChaiRound update"

    # Clean plain-text paragraphs (remove redundant inline URL line if shown as button)
    raw_lines = [ln.strip() for ln in (body or "").splitlines()]
    paragraphs: list[str] = []
    for ln in raw_lines:
        if not ln:
            continue
        if otp_code and otp_code in ln and "code" in ln.lower():
            paragraphs.append("Use the 6-digit code below to sign in to your ChaiRound account.")
            continue
        if otp_code and "expires in 10 minutes" in ln.lower():
            continue
        if cta_url and cta_url in ln:
            # Keep any label prefix before the URL if meaningful, else drop raw URL line
            cleaned = re.sub(r"(Vote here|View bill & payments|View bill|Vote now|View group|Join here)\s*:\s*https?://\S+", "", ln, flags=re.I).strip()
            cleaned = cleaned.replace(cta_url, "").strip(" :-·")
            if cleaned:
                paragraphs.append(cleaned)
            continue
        paragraphs.append(ln)

    if not paragraphs:
        paragraphs = [body.strip()] if body and body.strip() else []

    preheader = f"Your ChaiRound code is {otp_code}" if otp_code else (paragraphs[0][:120] if paragraphs else headline)

    return render_to_string(
        "emails/base_email.html",
        {
            "headline": headline,
            "preheader": preheader,
            "badge_label": badge_label,
            "badge_bg": badge_bg,
            "badge_fg": badge_fg,
            "paragraphs": paragraphs,
            "otp_code": otp_code,
            "cta_url": cta_url,
            "cta_label": cta_label or default_cta_label,
            "cta_bg": cta_bg,
            "cta_fg": cta_fg,
            "site_url": getattr(settings, "SITE_URL", "").rstrip("/"),
        },
    )


@shared_task(
    name="core.email_service.send_email_task",
    bind=True,
    max_retries=3,
    default_retry_delay=30,
)
def send_email_task(
    self,
    to_email: str,
    subject: str,
    body: str,
    email_type: str = "other",
    otp_code: str | None = None,
    cta_url: str | None = None,
    cta_label: str | None = None,
) -> bool:
    if not can_send_email():
        logger.warning("Daily email cap reached; skipping email to %s", to_email)
        return False
    try:
        html_body = None
        try:
            html_body = render_email_html(
                subject=subject,
                body=body,
                email_type=email_type,
                otp_code=otp_code,
                cta_url=cta_url,
                cta_label=cta_label,
            )
        except Exception as render_exc:
            logger.warning("HTML email render failed, sending plain text: %s", render_exc)

        from_email = settings.DEFAULT_FROM_EMAIL
        reply_to = [settings.EMAIL_HOST_USER] if getattr(settings, "EMAIL_HOST_USER", "") else None
        msg = EmailMultiAlternatives(
            subject=subject,
            body=body,
            from_email=from_email,
            to=[to_email],
            reply_to=reply_to,
        )
        if html_body:
            msg.attach_alternative(html_body, "text/html")
        msg.send(fail_silently=False)
        increment_email_counter()
        try:
            from analytics.models import EmailLog
            EmailLog.objects.create(email_type=email_type, recipient=to_email, status="sent")
        except Exception:
            pass
        return True
    except Exception as exc:
        logger.error("Email send failed (%s): %s", type(exc).__name__, str(exc))
        try:
            from analytics.models import EmailLog
            EmailLog.objects.create(
                email_type=email_type,
                recipient=to_email,
                status="failed",
                error_message=str(exc)[:500],
            )
        except Exception:
            pass
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return False


def queue_email(
    to_email: str,
    subject: str,
    body: str,
    email_type: str = "other",
    otp_code: str | None = None,
    cta_url: str | None = None,
    cta_label: str | None = None,
) -> None:
    """Queue email via Celery if Redis broker is active, otherwise send synchronously."""
    if not to_email:
        return
    try:
        if getattr(settings, "REDIS_URL", ""):
            send_email_task.delay(
                to_email,
                subject,
                body,
                email_type=email_type,
                otp_code=otp_code,
                cta_url=cta_url,
                cta_label=cta_label,
            )
            return
    except Exception:
        pass
    send_email_task(
        to_email,
        subject,
        body,
        email_type=email_type,
        otp_code=otp_code,
        cta_url=cta_url,
        cta_label=cta_label,
    )
