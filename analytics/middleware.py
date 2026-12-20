import logging
import uuid

from django.conf import settings

from .models import Visit
from .services import (
    VISITOR_COOKIE_NAME,
    extract_client_ip,
    extract_referrer_domain,
    hash_ip,
    is_dnt_enabled,
    lookup_geoip,
    parse_user_agent,
)
from .tasks import record_visit_task

logger = logging.getLogger(__name__)


class AnalyticsMiddleware:
    """
    Lightweight page-view tracking middleware.
    Skips static/media/admin/dashboard/favicon/robots/ws, bots, and DNT=1.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        new_visitor_id = None
        should_track = self._should_track(request)

        if should_track:
            raw_vid = request.COOKIES.get(VISITOR_COOKIE_NAME)
            try:
                visitor_id = str(uuid.UUID(raw_vid)) if raw_vid else None
            except ValueError:
                visitor_id = None

            if not visitor_id:
                visitor_id = str(uuid.uuid4())
                new_visitor_id = visitor_id
                # Ensure downstream views/track_event in the same request see it
                request.COOKIES[VISITOR_COOKIE_NAME] = visitor_id

        response = self.get_response(request)

        if should_track:
            if new_visitor_id:
                response.set_cookie(
                    VISITOR_COOKIE_NAME,
                    new_visitor_id,
                    max_age=60 * 60 * 24 * 365,  # 1 year
                    httponly=True,
                    samesite="Lax",
                    secure=getattr(settings, "SESSION_COOKIE_SECURE", False),
                )
            self._record_visit(request, visitor_id)

        return response

    def _should_track(self, request) -> bool:
        if request.method != "GET":
            return False
        if is_dnt_enabled(request):
            return False

        path = request.path or "/"
        dashboard_prefix = f"/{getattr(settings, 'DASHBOARD_URL_PREFIX', 'dashboard')}/"
        skip_prefixes = (
            "/static/",
            "/media/",
            "/admin/",
            dashboard_prefix,
            "/ws/",
            "/analytics/",
        )
        if path.startswith(skip_prefixes) or path in ("/favicon.ico", "/robots.txt"):
            return False

        ua_info = parse_user_agent(request.META.get("HTTP_USER_AGENT", ""))
        if ua_info["is_bot"]:
            return False

        request._analytics_ua_info = ua_info
        return True

    def _record_visit(self, request, visitor_id: str) -> None:
        try:
            ua_info = getattr(request, "_analytics_ua_info", None) or parse_user_agent(
                request.META.get("HTTP_USER_AGENT", "")
            )
            ip = extract_client_ip(request)
            country, city = lookup_geoip(ip)
            payload = {
                "path": (request.path or "/")[:255],
                "referrer_domain": extract_referrer_domain(request.META.get("HTTP_REFERER", "")),
                "session_key": (getattr(request.session, "session_key", None) or "")[:64],
                "visitor_id": visitor_id,
                "device_type": ua_info["device_type"],
                "browser": ua_info["browser"],
                "os": ua_info["os"],
                "country": country,
                "city": city,
                "ip_hash": hash_ip(ip),
                "utm_source": (request.GET.get("utm_source") or "")[:100],
                "utm_medium": (request.GET.get("utm_medium") or "")[:100],
                "utm_campaign": (request.GET.get("utm_campaign") or "")[:100],
            }

            try:
                if getattr(settings, "REDIS_URL", ""):
                    record_visit_task.delay(**payload)
                    return
            except Exception:
                pass

            Visit.objects.create(**payload)
        except Exception as exc:
            logger.warning("Failed to record visit: %s", exc)
