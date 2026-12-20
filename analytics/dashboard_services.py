from datetime import date, datetime, time, timedelta
from typing import Any

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import Count
from django.db.models.functions import TruncDate
from django.utils import timezone

from tea.models import Bill, Group, PayerPick, Poll, Vote
from .models import Visit

User = get_user_model()


def resolve_date_range(range_key: str, start_str: str = "", end_str: str = "") -> tuple[datetime, datetime, datetime, datetime, str]:
    tz = timezone.get_current_timezone()
    today = timezone.localdate()

    if range_key == "custom" and start_str and end_str:
        try:
            s_date = date.fromisoformat(start_str)
            e_date = date.fromisoformat(end_str)
            if s_date <= e_date:
                start_dt = timezone.make_aware(datetime.combine(s_date, time.min), tz)
                end_dt = timezone.make_aware(datetime.combine(e_date + timedelta(days=1), time.min), tz)
                span = end_dt - start_dt
                return start_dt, end_dt, start_dt - span, start_dt, "custom"
        except ValueError:
            pass

    days_map = {"today": 1, "7d": 7, "30d": 30, "90d": 90}
    if range_key not in days_map:
        range_key = "7d"
    days = days_map[range_key]

    end_dt = timezone.make_aware(datetime.combine(today + timedelta(days=1), time.min), tz)
    start_dt = end_dt - timedelta(days=days)
    prev_end_dt = start_dt
    prev_start_dt = prev_end_dt - timedelta(days=days)
    return start_dt, end_dt, prev_start_dt, prev_end_dt, range_key


def _pct_change(current: float, previous: float) -> float | None:
    if previous == 0:
        return None if current == 0 else 100.0
    return round(((current - previous) / previous) * 100.0, 1)


def get_overview_metrics(start_dt: datetime, end_dt: datetime, prev_start: datetime, prev_end: datetime) -> dict[str, Any]:
    cache_key = f"dash:overview:{start_dt.isoformat()}:{end_dt.isoformat()}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    def _period_stats(s: datetime, e: datetime) -> dict[str, Any]:
        visits_qs = Visit.objects.filter(timestamp__gte=s, timestamp__lt=e)
        visits = visits_qs.count()
        unique_visitors = visits_qs.values("visitor_id").distinct().count()
        polls_count = Poll.objects.filter(created_at__gte=s, created_at__lt=e).count()
        votes = Vote.objects.filter(updated_at__gte=s, updated_at__lt=e).count()
        spins = PayerPick.objects.filter(created_at__gte=s, created_at__lt=e).count()
        active_groups = Group.objects.filter(polls__created_at__gte=s, polls__created_at__lt=e).distinct().count()
        users_count = User.objects.filter(is_active=True).count()
        return {
            "visits": visits,
            "unique_visitors": unique_visitors,
            "polls": polls_count,
            "votes": votes,
            "spins": spins,
            "active_groups": active_groups,
            "users_count": users_count,
        }

    cur = _period_stats(start_dt, end_dt)
    prev = _period_stats(prev_start, prev_end)

    series_rows = (
        Visit.objects.filter(timestamp__gte=start_dt, timestamp__lt=end_dt)
        .annotate(day=TruncDate("timestamp"))
        .values("day")
        .annotate(visits=Count("id"), unique_visitors=Count("visitor_id", distinct=True))
        .order_by("day")
    )

    result = {
        "kpis": [
            {"label": "Total visits", "value": cur["visits"], "change": _pct_change(cur["visits"], prev["visits"])},
            {"label": "Unique visitors", "value": cur["unique_visitors"], "change": _pct_change(cur["unique_visitors"], prev["unique_visitors"])},
            {"label": "Active users", "value": cur["users_count"], "change": None},
            {"label": "Active groups", "value": cur["active_groups"], "change": _pct_change(cur["active_groups"], prev["active_groups"])},
            {"label": "Daily polls", "value": cur["polls"], "change": _pct_change(cur["polls"], prev["polls"])},
            {"label": "Total votes", "value": cur["votes"], "change": _pct_change(cur["votes"], prev["votes"])},
        ],
        "chart": {
            "labels": [row["day"].isoformat() for row in series_rows],
            "visits": [row["visits"] for row in series_rows],
            "unique": [row["unique_visitors"] for row in series_rows],
        },
    }
    cache.set(cache_key, result, timeout=60)
    return result


def get_online_now_count() -> int:
    cutoff = timezone.now() - timedelta(minutes=5)
    return Visit.objects.filter(timestamp__gte=cutoff).values("visitor_id").distinct().count()


def get_audience_metrics(start_dt: datetime, end_dt: datetime) -> dict[str, Any]:
    cache_key = f"dash:audience:{start_dt.isoformat()}:{end_dt.isoformat()}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    qs = Visit.objects.filter(timestamp__gte=start_dt, timestamp__lt=end_dt)
    period_visitors = set(qs.values_list("visitor_id", flat=True).distinct())
    prior_visitors = set(
        Visit.objects.filter(timestamp__lt=start_dt, visitor_id__in=period_visitors)
        .values_list("visitor_id", flat=True)
        .distinct()
    )
    returning_count = len(prior_visitors)
    new_count = max(len(period_visitors) - returning_count, 0)

    result = {
        "new_vs_returning": {"new": new_count, "returning": returning_count},
        "devices": list(qs.values("device_type").annotate(count=Count("id")).order_by("-count")),
        "browsers": list(qs.exclude(browser="").values("browser").annotate(count=Count("id")).order_by("-count")[:8]),
        "oses": list(qs.exclude(os="").values("os").annotate(count=Count("id")).order_by("-count")[:8]),
        "countries": list(qs.exclude(country="").values("country").annotate(count=Count("id")).order_by("-count")[:10]),
        "cities": list(qs.exclude(city="").values("city", "country").annotate(count=Count("id")).order_by("-count")[:10]),
        "referrers": list(qs.exclude(referrer_domain="").values("referrer_domain").annotate(count=Count("id")).order_by("-count")[:10]),
        "utms": list(qs.exclude(utm_campaign="").values("utm_campaign", "utm_source", "utm_medium").annotate(count=Count("id")).order_by("-count")[:10]),
    }
    cache.set(cache_key, result, timeout=60)
    return result


def get_popular_choices(start_dt: datetime, end_dt: datetime) -> dict[str, Any]:
    top_items = list(
        Vote.objects.filter(updated_at__gte=start_dt, updated_at__lt=end_dt, is_skip=False, item__isnull=False)
        .values("item__name")
        .annotate(count=Count("id"))
        .order_by("-count")[:25]
    )
    return {
        "top_options": [{"text": r["item__name"], "count": r["count"]} for r in top_items],
        "top_winners": [],
    }


def get_funnel_metrics(start_dt: datetime, end_dt: datetime) -> list[dict[str, Any]]:
    unique_visits = Visit.objects.filter(timestamp__gte=start_dt, timestamp__lt=end_dt).values("visitor_id").distinct().count()
    groups_created = Group.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt).count()
    polls_opened = Poll.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt).count()
    polls_closed = Poll.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt, status=Poll.Status.CLOSED).count()
    bills_created = Bill.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt).count()

    steps = [
        ("Unique visitors", unique_visits),
        ("Groups created", groups_created),
        ("Polls opened", polls_opened),
        ("Polls closed", polls_closed),
        ("Bills generated", bills_created),
    ]

    output = []
    prev_val = None
    top_val = steps[0][1]
    for name, val in steps:
        conv_prev = round((val / prev_val) * 100, 1) if prev_val and prev_val > 0 else (100.0 if prev_val is None else 0.0)
        conv_top = round((val / top_val) * 100, 1) if top_val > 0 else 0.0
        output.append({"step": name, "count": val, "conversion_from_prev": conv_prev, "conversion_from_top": conv_top})
        prev_val = val
    return output
