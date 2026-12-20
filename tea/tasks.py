from datetime import timedelta
from celery import shared_task
from django.conf import settings
from django.utils import timezone

from core.email_service import queue_email
from .models import Group, Poll
from .poll_service import close_poll_and_finalize, create_daily_poll, notify_poll_opened


@shared_task(name="tea.tasks.sweep_daily_polls")
def sweep_daily_polls() -> dict[str, int]:
    """
    Runs every minute via Celery Beat:
    1. Opens today's poll for any group whose open time has passed (recovers missed creations).
    2. Closes any open poll whose closes_at has passed, picks the payer, and generates the bill.
    """
    now = timezone.localtime(timezone.now())
    today = now.date()
    opened = 0
    closed = 0

    for group in Group.objects.select_related("default_shop").all():
        if now.time() >= group.poll_open_time:
            poll, created = create_daily_poll(group, target_date=today)
            if created and poll:
                opened += 1
                notify_poll_opened(poll)

    overdue_polls = Poll.objects.filter(status=Poll.Status.OPEN, closes_at__lte=now)
    for poll in overdue_polls:
        close_poll_and_finalize(poll)
        closed += 1

    return {"opened": opened, "closed": closed}


@shared_task(name="tea.tasks.send_closing_reminders")
def send_closing_reminders() -> int:
    """Send 10-minute closing reminder emails to members who haven't voted yet."""
    now = timezone.now()
    window_end = now + timedelta(minutes=10)
    polls = Poll.objects.filter(
        status=Poll.Status.OPEN,
        reminder_sent=False,
        closes_at__gt=now,
        closes_at__lte=window_end,
    ).select_related("group")

    sent = 0
    site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
    for poll in polls:
        voted_ids = set(poll.votes.values_list("member_id", flat=True))
        poll_url = f"{site_url}/g/{poll.group.code}/"
        for m in poll.group.memberships.filter(active=True).select_related("user__profile"):
            if m.id in voted_ids:
                continue
            profile = getattr(m.user, "profile", None)
            if profile and (not profile.email_poll_reminder or profile.is_deleted):
                continue
            if m.user.email:
                queue_email(
                    m.user.email,
                    f"ChaiRound: 10 mins left to vote in {poll.group.name}!",
                    f"The {poll.group.name} tea poll closes in ~10 minutes.\n\nVote now: {poll_url}",
                )
                sent += 1
        poll.reminder_sent = True
        poll.save(update_fields=["reminder_sent"])

    return sent
