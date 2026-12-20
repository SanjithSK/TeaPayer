import hashlib
import logging
import os
import re
import uuid
from datetime import date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlparse

from django.conf import settings
from django.db.models import Count
from django.utils import timezone
from user_agents import parse as ua_parse

from .models import DailyStats, Event, Visit

logger = logging.getLogger(__name__)

BOT_UA_RE = re.compile(
    r"(bot|crawl|spider|slurp|mediapartners|bingpreview|facebookexternalhit|"
    r"whatsapp|telegrambot|twitterbot|linkedinbot|headlesschrome|lighthouse|"
    r"curl|wget|python-requests|aiohttp)",
    re.IGNORECASE,
)

VISITOR_COOKIE_NAME = "sv_vid"


def hash_ip(ip: str) -> str:
    """Return SHA-256 hex digest of IP + secret salt. Never store raw IP."""
    salt = getattr(settings, "ANALYTICS_IP_SALT", "dev-salt")
    payload = f"{ip or 'unknown'}:{salt}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def extract_client_ip(request) -> str:
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "") or ""


def extract_referrer_domain(referer: str) -> str:
    if not referer:
        return ""
    try:
        netloc = urlparse(referer).netloc.lower()
        return netloc[:255]
    except Exception:
        return ""


def parse_user_agent(ua_string: str) -> dict[str, Any]:
    """Parse User-Agent into device_type, browser, os, and is_bot without storing raw UA."""
    ua_string = ua_string or ""
    parsed = ua_parse(ua_string)
    is_bot = bool(parsed.is_bot or BOT_UA_RE.search(ua_string))

    if parsed.is_mobile:
        device_type = Visit.DeviceType.MOBILE
    elif parsed.is_tablet:
        device_type = Visit.DeviceType.TABLET
    else:
        device_type = Visit.DeviceType.DESKTOP

    browser = (parsed.browser.family or "")[:64]
    os_name = (parsed.os.family or "")[:64]
    return {
        "is_bot": is_bot,
        "device_type": device_type,
        "browser": browser,
        "os": os_name,
    }


def lookup_geoip(ip: str) -> tuple[str, str]:
    """Optional GeoIP2 lookup using GeoLite2-City.mmdb; skips gracefully if missing."""
    db_path = getattr(settings, "GEOIP2_PATH", "")
    if not db_path or not ip or not os.path.exists(db_path):
        return "", ""
    try:
        import geoip2.database

        with geoip2.database.Reader(db_path) as reader:
            resp = reader.city(ip)
            country = (resp.country.name or "")[:100]
            city = (resp.city.name or "")[:100]
            return country, city
    except Exception:
        return "", ""


def is_dnt_enabled(request_or_scope) -> bool:
    """Check if Do Not Track (DNT: 1) is set on a Django request or Channels scope."""
    try:
        if hasattr(request_or_scope, "META"):
            return request_or_scope.META.get("HTTP_DNT") == "1"
        if isinstance(request_or_scope, dict):
            headers = dict(request_or_scope.get("headers") or [])
            return headers.get(b"dnt", b"").decode("ascii", "ignore") == "1"
    except Exception:
        pass
    return False


def _extract_visitor_id(request_or_scope) -> str | None:
    raw = None
    try:
        if hasattr(request_or_scope, "COOKIES"):
            raw = request_or_scope.COOKIES.get(VISITOR_COOKIE_NAME)
        elif isinstance(request_or_scope, dict):
            cookies = request_or_scope.get("cookies") or {}
            raw = cookies.get(VISITOR_COOKIE_NAME)
        if raw:
            return str(uuid.UUID(raw))
    except Exception:
        return None
    return None


def track_event(name: str, request_or_scope, room=None) -> None:
    """
    Record an analytics Event asynchronously via Celery, falling back to sync write.
    Swallows and logs any errors so room/voting flows never break.
    """
    try:
        if is_dnt_enabled(request_or_scope):
            return
        visitor_id = _extract_visitor_id(request_or_scope)
        room_code = getattr(room, "code", "") if room is not None else ""

        from .tasks import record_event_task

        try:
            if getattr(settings, "REDIS_URL", ""):
                record_event_task.delay(name=name, room_code=room_code, visitor_id=visitor_id)
                return
        except Exception:
            pass

        Event.objects.create(
            name=name,
            room_code=room_code,
            visitor_id=visitor_id,
        )
    except Exception as exc:
        logger.warning("Failed to track event %s: %s", name, exc)


def aggregate_daily_stats_for_date(target_date: date) -> DailyStats:
    """Aggregate Visit, Group/Poll, Vote, and PayerPick counts for `target_date` into DailyStats."""
    from tea.models import PayerPick, Poll, Vote

    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(target_date, time.min), tz)
    end_dt = start_dt + timedelta(days=1)

    visits_qs = Visit.objects.filter(timestamp__gte=start_dt, timestamp__lt=end_dt)
    visits_count = visits_qs.count()
    unique_visitors = visits_qs.values("visitor_id").distinct().count()
    rooms_created = Poll.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt).count()
    votes_count = Vote.objects.filter(updated_at__gte=start_dt, updated_at__lt=end_dt).count()
    spins_count = PayerPick.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt).count()

    obj, _ = DailyStats.objects.update_or_create(
        date=target_date,
        defaults={
            "visits": visits_count,
            "unique_visitors": unique_visitors,
            "rooms_created": rooms_created,
            "votes": votes_count,
            "spins": spins_count,
        },
    )
    return obj


def purge_old_visits(days: int = 180) -> int:
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = Visit.objects.filter(timestamp__lt=cutoff).delete()
    return deleted


def purge_before_date(cutoff_date: date) -> tuple[int, int, int]:
    tz = timezone.get_current_timezone()
    cutoff_dt = timezone.make_aware(datetime.combine(cutoff_date, time.min), tz)
    v_del, _ = Visit.objects.filter(timestamp__lt=cutoff_dt).delete()
    e_del, _ = Event.objects.filter(timestamp__lt=cutoff_dt).delete()
    d_del, _ = DailyStats.objects.filter(date__lt=cutoff_date).delete()
    return v_del, e_del, d_del
