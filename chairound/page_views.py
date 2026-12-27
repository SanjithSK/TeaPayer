from urllib.parse import quote

from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET

from api import split_views, superadmin_views, tea_views
from tea.models import Group, Membership, Poll

ADMIN_NAV = [
    ("overview", "Overview"),
    ("users", "Users"),
    ("groups", "Groups"),
    ("catalog", "Catalog"),
    ("suggestions", "Suggestions"),
    ("polls", "Polls & Bills"),
    ("analytics", "Analytics"),
    ("communication", "Communication"),
    ("health", "System Health"),
    ("audit", "Audit Log"),
]


def _login_redirect(request):
    return redirect(f"/login/?next={quote(request.get_full_path())}")


def _user_groups(user):
    if not user.is_authenticated:
        return []
    return list(
        Group.objects.filter(memberships__user=user, memberships__active=True, is_active=True)
        .order_by("name")
        .distinct()
    )


def _require_group_member(request, code: str) -> Group:
    if not request.user.is_authenticated:
        return None
    group = Group.objects.filter(code=code, is_active=True).first()
    if not group or not Membership.objects.filter(group=group, user=request.user, active=True).exists():
        raise Http404
    return group


def _require_group_owner(request, code: str) -> Group:
    group = _require_group_member(request, code)
    m = Membership.objects.filter(group=group, user=request.user, active=True).first()
    if not m or not m.is_owner:
        raise Http404
    return group


@require_GET
def login_page(request):
    if request.user.is_authenticated:
        return redirect(request.GET.get("next") or "/")
    ctx = {
        "google_client_id": getattr(settings, "GOOGLE_CLIENT_ID", ""),
        "initial_state": {
            "next": request.GET.get("next") or "/",
            "google_client_id": getattr(settings, "GOOGLE_CLIENT_ID", ""),
        },
    }
    return render(request, "accounts/login.html", ctx)


@require_GET
def privacy_page(request):
    return render(request, "analytics/privacy.html", {"user_groups": _user_groups(request.user)})


@require_GET
def profile_page(request):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    from accounts.services import get_or_create_profile
    prof = get_or_create_profile(request.user)
    ctx = {
        "user_groups": _user_groups(request.user),
        "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
        "initial_state": {
            "display_name": prof.display_name or request.user.first_name or request.user.username,
            "upi_id": prof.upi_id,
            **prof.get_avatar_payload(),
            "email_poll_opened": prof.email_poll_opened,
            "email_poll_reminder": prof.email_poll_reminder,
            "email_payer_picked": prof.email_payer_picked,
            "email_bill_reminder": prof.email_bill_reminder,
        },
    }
    return render(request, "accounts/profile.html", ctx)


@require_GET
def home_page(request):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    res = tea_views.home_api_view(request)
    data = dict(res.data)
    data["prefill_join"] = request.GET.get("join", "")
    return render(
        request,
        "tea/home.html",
        {
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": data,
        },
    )


@require_GET
def group_today_page(request, code: str):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    group = _require_group_member(request, code)
    from api import timeline_views
    res = tea_views.group_today_api(request, code=code)
    if res.status_code == 404:
        raise Http404
    tl_res = timeline_views.group_timeline_api(request, code=code)
    initial = dict(res.data)
    if tl_res.status_code == 200:
        initial["timeline"] = tl_res.data
    return render(
        request,
        "tea/group_today.html",
        {
            "group": group,
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": initial,
        },
    )


@require_GET
def poll_by_id_page(request, poll_id: int):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    poll = get_object_or_404(Poll.objects.select_related("group"), id=poll_id)
    _require_group_member(request, poll.group.code)
    return redirect(f"/groups/{poll.group.code}/?poll={poll.id}")


@require_GET
def group_menu_page(request, code: str):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    group = _require_group_member(request, code)
    res = tea_views.menu_api(request, code=code)
    data = dict(res.data)
    data["code"] = group.code
    return render(
        request,
        "tea/menu.html",
        {
            "group": group,
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": data,
        },
    )


@require_GET
def group_schedules_page(request, code: str):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    group = _require_group_owner(request, code)
    res = tea_views.schedules_api(request, code=code)
    data = dict(res.data)
    data["code"] = group.code
    return render(
        request,
        "tea/schedules.html",
        {
            "group": group,
            "is_owner": True,
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": data,
        },
    )


@require_GET
def group_turns_page(request, code: str):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    group = _require_group_member(request, code)
    res = tea_views.fairness_api(request, code=code)
    data = dict(res.data)
    data["code"] = group.code
    return render(
        request,
        "tea/fairness.html",
        {
            "group": group,
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": data,
        },
    )


@require_GET
def group_dues_page(request, code: str):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    group = _require_group_member(request, code)
    res = split_views.group_dues_v2_api(request, code=code)
    data = dict(res.data)
    data["code"] = group.code
    return render(
        request,
        "tea/unpaid.html",
        {
            "group": group,
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": data,
        },
    )


@require_GET
def split_page(request, bill_id: int):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    res = split_views.bill_split_api(request, bill_id=bill_id)
    if res.status_code == 404:
        raise Http404
    group = Group.objects.filter(code=res.data["bill"]["group_code"]).first()
    return render(
        request,
        "tea/split.html",
        {
            "group": group,
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": res.data,
        },
    )


@require_GET
def group_history_page(request, code: str):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    group = _require_group_member(request, code)
    res = tea_views.history_api(request, code=code)
    data = dict(res.data)
    data["code"] = group.code
    return render(
        request,
        "tea/history.html",
        {
            "group": group,
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": data,
        },
    )


@require_GET
def group_settings_page(request, code: str):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    group = _require_group_owner(request, code)
    res = tea_views.group_settings_api(request, code=code)
    return render(
        request,
        "tea/settings.html",
        {
            "group": group,
            "is_owner": True,
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": res.data,
        },
    )


@require_GET
def group_info_page(request, code: str):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    group = _require_group_member(request, code)
    res = tea_views.group_info_api(request, code=code)
    return render(
        request,
        "tea/group_info.html",
        {
            "group": group,
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": res.data,
        },
    )


@require_GET
def group_more_page(request, code: str):
    if not request.user.is_authenticated:
        return _login_redirect(request)
    group = _require_group_member(request, code)
    membership = Membership.objects.filter(group=group, user=request.user, active=True).first()
    return render(
        request,
        "tea/more.html",
        {
            "group": group,
            "is_admin": bool(membership and membership.is_owner),
            "user_groups": _user_groups(request.user),
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
        },
    )


@require_GET
def superadmin_page(request, section: str = "overview"):
    if not request.user.is_authenticated or not request.user.is_superuser:
        raise Http404
    view_map = {
        "overview": superadmin_views.sa_overview_api,
        "users": superadmin_views.sa_users_api,
        "groups": superadmin_views.sa_groups_api,
        "catalog": superadmin_views.sa_catalog_api,
        "suggestions": superadmin_views.sa_suggestions_api,
        "polls": superadmin_views.sa_polls_api,
        "analytics": superadmin_views.sa_analytics_api,
        "communication": superadmin_views.sa_communication_api,
        "health": superadmin_views.sa_health_api,
        "audit": superadmin_views.sa_audit_api,
    }
    fn = view_map.get(section)
    if not fn:
        raise Http404
    res = fn(request)
    title = dict(ADMIN_NAV).get(section, "Overview")
    resp = render(
        request,
        "analytics/panel.html",
        {
            "admin_nav": ADMIN_NAV,
            "active_section": section,
            "section_title": title,
            "dashboard_prefix": getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/"),
            "initial_state": {"section": section, "payload": res.data},
        },
    )
    resp["X-Robots-Tag"] = "noindex, nofollow"
    resp["X-Frame-Options"] = "DENY"
    return resp
