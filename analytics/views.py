import csv
import json

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from tea.models import Group, Poll
from .dashboard_services import (
    get_audience_metrics,
    get_funnel_metrics,
    get_online_now_count,
    get_overview_metrics,
    get_popular_choices,
    resolve_date_range,
)
from .decorators import apply_dashboard_security_headers, superuser_required
from .models import Event, Visit
from .services import track_event


def _date_context(request):
    range_key = request.GET.get("range", "7d")
    start_str = request.GET.get("start", "")
    end_str = request.GET.get("end", "")
    start_dt, end_dt, prev_start, prev_end, normalized = resolve_date_range(
        range_key, start_str, end_str
    )
    return {
        "range_key": normalized,
        "start_str": start_str,
        "end_str": end_str,
        "start_dt": start_dt,
        "end_dt": end_dt,
        "prev_start": prev_start,
        "prev_end": prev_end,
    }


def dashboard_login(request):
    if request.user.is_authenticated and request.user.is_superuser:
        return redirect("analytics:overview")

    error = ""
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request=request, username=username, password=password)
        if getattr(request, "axes_locked_out", False):
            error = "Too many failed attempts. Please wait 15 minutes before trying again."
        elif user is not None and user.is_superuser:
            login(request, user)
            return redirect("analytics:overview")
        else:
            error = "Invalid credentials."

    resp = render(request, "analytics/login.html", {"error": error})
    return apply_dashboard_security_headers(resp)


@require_POST
@superuser_required
def dashboard_logout(request):
    logout(request)
    return redirect("analytics:login")


@require_GET
@superuser_required
def overview(request):
    ctx = _date_context(request)
    data = get_overview_metrics(
        ctx["start_dt"], ctx["end_dt"], ctx["prev_start"], ctx["prev_end"]
    )
    return render(
        request,
        "analytics/overview.html",
        {
            **ctx,
            "active_tab": "overview",
            "kpis": data["kpis"],
            "chart_json": json.dumps(data["chart"]),
            "online_now": get_online_now_count(),
        },
    )


@require_GET
@superuser_required
def audience(request):
    ctx = _date_context(request)
    data = get_audience_metrics(ctx["start_dt"], ctx["end_dt"])
    return render(
        request,
        "analytics/audience.html",
        {
            **ctx,
            "active_tab": "audience",
            "audience": data,
            "audience_json": json.dumps(data),
        },
    )


@require_GET
@superuser_required
def rooms_list(request):
    ctx = _date_context(request)
    query = request.GET.get("q", "").strip()

    qs = (
        Group.objects.all()
        .annotate(
            participant_count=Count("memberships", distinct=True),
            poll_count=Count("polls", distinct=True),
        )
        .order_by("-created_at")
    )
    if query:
        qs = qs.filter(Q(code__icontains=query) | Q(name__icontains=query))

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "analytics/rooms.html",
        {
            **ctx,
            "active_tab": "rooms",
            "page_obj": page_obj,
            "query": query,
            "status_filter": "",
        },
    )


@require_GET
@superuser_required
def room_detail_analytics(request, code: str):
    group = get_object_or_404(Group, code=code.upper())
    active_participants = group.memberships.filter(active=True).select_related("user__profile").order_by("joined_at")
    removed_participants = group.memberships.filter(active=False).select_related("user__profile").order_by("joined_at")
    polls = group.polls.order_by("-date")[:20]

    return render(
        request,
        "analytics/room_detail.html",
        {
            "active_tab": "rooms",
            "group": group,
            "participants": active_participants,
            "removed_participants": removed_participants,
            "polls": polls,
        },
    )


@require_GET
@superuser_required
def popular_choices(request):
    ctx = _date_context(request)
    data = get_popular_choices(ctx["start_dt"], ctx["end_dt"])
    return render(
        request,
        "analytics/popular.html",
        {
            **ctx,
            "active_tab": "popular",
            **data,
        },
    )


@require_GET
@superuser_required
def funnel(request):
    ctx = _date_context(request)
    steps = get_funnel_metrics(ctx["start_dt"], ctx["end_dt"])
    return render(
        request,
        "analytics/funnel.html",
        {
            **ctx,
            "active_tab": "funnel",
            "steps": steps,
        },
    )


@require_GET
@superuser_required
def activity_feed(request):
    events = Event.objects.order_by("-timestamp")[:100]
    return render(
        request,
        "analytics/activity.html",
        {
            "active_tab": "activity",
            "events": events,
        },
    )


@require_GET
@superuser_required
def activity_feed_json(request):
    events = Event.objects.order_by("-timestamp")[:100]
    data = [
        {
            "id": e.id,
            "name": e.get_name_display(),
            "raw_name": e.name,
            "room_code": e.room_code,
            "timestamp": e.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
        }
        for e in events
    ]
    return JsonResponse({"events": data, "online_now": get_online_now_count()})


@require_GET
@superuser_required
def export_csv(request):
    ctx = _date_context(request)
    export_type = request.GET.get("type", "").strip()

    if export_type == "visits":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="spinvote-visits-{ctx["range_key"]}.csv"'
        writer = csv.writer(response)
        writer.writerow(["timestamp", "path", "referrer_domain", "visitor_id", "device_type", "browser", "os", "country", "city", "utm_source", "utm_medium", "utm_campaign"])
        for v in Visit.objects.filter(timestamp__gte=ctx["start_dt"], timestamp__lt=ctx["end_dt"]).iterator():
            writer.writerow([v.timestamp.isoformat(), v.path, v.referrer_domain, v.visitor_id, v.device_type, v.browser, v.os, v.country, v.city, v.utm_source, v.utm_medium, v.utm_campaign])
        return response

    if export_type == "events":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="spinvote-events-{ctx["range_key"]}.csv"'
        writer = csv.writer(response)
        writer.writerow(["timestamp", "name", "room_code", "visitor_id"])
        for e in Event.objects.filter(timestamp__gte=ctx["start_dt"], timestamp__lt=ctx["end_dt"]).iterator():
            writer.writerow([e.timestamp.isoformat(), e.name, e.room_code, e.visitor_id or ""])
        return response

    if export_type == "rooms":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="chairound-groups-{ctx["range_key"]}.csv"'
        writer = csv.writer(response)
        writer.writerow(["code", "name", "created_at", "members", "polls"])
        qs = Group.objects.annotate(
            m_count=Count("memberships", distinct=True),
            p_count=Count("polls", distinct=True),
        )
        for g in qs.iterator():
            writer.writerow([g.code, g.name, g.created_at.isoformat(), g.m_count, g.p_count])
        return response

    return render(
        request,
        "analytics/export.html",
        {
            **ctx,
            "active_tab": "export",
        },
    )


@require_GET
def privacy_policy(request):
    return render(request, "analytics/privacy.html")


@require_GET
def robots_txt(request):
    prefix = getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard")
    content = f"User-agent: *\nDisallow: /{prefix}/\nDisallow: /admin/\n"
    return HttpResponse(content, content_type="text/plain")
