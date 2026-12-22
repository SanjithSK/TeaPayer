from datetime import timedelta
from celery import shared_task
from django.conf import settings
from django.utils import timezone

from core.email_service import queue_email
from .models import Poll, PollSchedule
from .poll_service import (
    close_poll_and_finalize,
    create_poll_for_schedule,
    notify_poll_opened,
)


@shared_task(name="tea.tasks.sweep_daily_polls")
def sweep_daily_polls() -> dict[str, int]:
    """
    Runs every minute via Celery Beat:
    1. Opens today's poll for every active PollSchedule whose open_time has passed.
    2. Closes any open poll whose closes_at has passed, picks the payer, and generates the bill.
    """
    now = timezone.localtime(timezone.now())
    today = now.date()
    opened = 0
    closed = 0

    schedules = PollSchedule.objects.filter(
        active=True, group__is_active=True
    ).select_related("group", "default_shop")

    for schedule in schedules:
        if now.time() >= schedule.open_time:
            poll, created = create_poll_for_schedule(schedule, target_date=today)
            if created and poll:
                opened += 1
                notify_poll_opened(poll)

    from django.db.models import Q
    overdue_polls = Poll.objects.filter(
        deleted_at__isnull=True, status=Poll.Status.OPEN
    ).filter(Q(auto_close_at__lte=now) | Q(closes_at__lte=now))
    for poll in overdue_polls:
        close_poll_and_finalize(poll)
        closed += 1

    return {"opened": opened, "closed": closed}


@shared_task(name="tea.tasks.send_closing_reminders")
def send_closing_reminders() -> int:
    """Send closing reminder emails per schedule's reminder_minutes to members who haven't voted."""
    now = timezone.now()
    polls = Poll.objects.filter(
        deleted_at__isnull=True,
        status=Poll.Status.OPEN,
        reminder_sent=False,
        closes_at__gt=now,
    ).select_related("group", "schedule")

    sent = 0
    site_url = getattr(settings, "SITE_URL", "http://127.0.0.1:8000").rstrip("/")
    for poll in polls:
        rem_mins = poll.schedule.reminder_minutes if poll.schedule else 10
        if now + timedelta(minutes=rem_mins) < poll.closes_at:
            continue

        voted_ids = set(poll.votes.values_list("member_id", flat=True))
        poll_url = f"{site_url}/g/{poll.group.code}/?poll={poll.id}"
        for m in poll.group.memberships.filter(active=True).select_related("user__profile"):
            if m.id in voted_ids:
                continue
            profile = getattr(m.user, "profile", None)
            if profile and (not profile.email_poll_reminder or profile.is_deleted):
                continue
            if m.user.email:
                queue_email(
                    m.user.email,
                    f"ChaiRound: {rem_mins} mins left to vote in {poll.display_title}!",
                    f"The {poll.group.name} ({poll.display_title}) poll closes in ~{rem_mins} minutes.\n\nVote now: {poll_url}",
                    email_type="reminder",
                )
                sent += 1
        poll.reminder_sent = True
        poll.save(update_fields=["reminder_sent"])

    return sent


@shared_task(name="tea.tasks.purge_deleted_polls")
def purge_deleted_polls() -> int:
    """Permanently purge soft-deleted polls older than 30 days."""
    cutoff = timezone.now() - timedelta(days=30)
    qs = Poll.objects.filter(deleted_at__isnull=False, deleted_at__lt=cutoff)
    count = qs.count()
    qs.delete()
    return count
