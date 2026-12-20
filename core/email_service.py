import logging
from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.utils import timezone

logger = logging.getLogger(__name__)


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


@shared_task(
    name="core.email_service.send_email_task",
    bind=True,
    max_retries=3,
    default_retry_delay=30,
)
def send_email_task(self, to_email: str, subject: str, body: str, email_type: str = "other") -> bool:
    if not can_send_email():
        logger.warning("Daily email cap reached; skipping email to %s", to_email)
        return False
    try:
        send_mail(
            subject=subject,
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[to_email],
            fail_silently=False,
        )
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


def queue_email(to_email: str, subject: str, body: str, email_type: str = "other") -> None:
    """Queue email via Celery if Redis broker is active, otherwise send synchronously."""
    if not to_email:
        return
    try:
        if getattr(settings, "REDIS_URL", ""):
            send_email_task.delay(to_email, subject, body, email_type=email_type)
            return
    except Exception:
        pass
    send_email_task(to_email, subject, body, email_type=email_type)
