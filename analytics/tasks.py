import logging
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from .models import Event, Visit
from .services import aggregate_daily_stats_for_date, purge_old_visits

logger = logging.getLogger(__name__)


@shared_task(name="analytics.tasks.record_visit_task")
def record_visit_task(**kwargs) -> None:
    try:
        Visit.objects.create(**kwargs)
    except Exception as exc:
        logger.warning("record_visit_task failed: %s", exc)


@shared_task(name="analytics.tasks.record_event_task")
def record_event_task(name: str, room_code: str = "", visitor_id: str | None = None) -> None:
    try:
        Event.objects.create(name=name, room_code=room_code, visitor_id=visitor_id)
    except Exception as exc:
        logger.warning("record_event_task failed: %s", exc)


@shared_task(name="analytics.tasks.aggregate_daily_stats")
def aggregate_daily_stats() -> dict[str, int]:
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    aggregate_daily_stats_for_date(yesterday)
    aggregate_daily_stats_for_date(today)
    purged = purge_old_visits(days=180)
    return {"purged_visits": purged}
