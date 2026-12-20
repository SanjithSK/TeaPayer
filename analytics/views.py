import csv
import json
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.db.models import Count, Max, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.services import get_or_create_profile
from core.email_service import queue_email
from core.utils import sanitize_text
from tea.models import (
    AuditLog,
    Bill,
    CatalogSuggestion,
    Group,
    Item,
    Membership,
    Payment,
    Poll,
    Shop,
    Vote,
)
from tea.rotation import get_or_create_active_cycle
from .dashboard_services import resolve_date_range
from .decorators import apply_dashboard_security_headers, superuser_required
from .models import Announcement, EmailLog, SiteConfig, SuperadminAuditLog
from .superadmin_services import (
    get_full_analytics_suite,
    get_superadmin_overview,
    log_superadmin_action,
    mask_upi,
    preview_and_import_catalog_csv,
)

User = get_user_model()


def _date_context(request):
    range_key = request.GET.get("range", "30d")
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
            error = "Too many failed attempts. Please wait 15 minutes."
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


# 1. OVERVIEW
@require_GET
@superuser_required
def overview(request):
    ctx = _date_context(request)
    data = get_superadmin_overview(ctx["start_dt"], ctx["end_dt"])
    failed_emails = EmailLog.objects.filter(status="failed").count()
    pending_suggestions = CatalogSuggestion.objects.filter(status=CatalogSuggestion.Status.PENDING).count()

    return render(
        request,
        "analytics/overview.html",
        {
            **ctx,
            "active_tab": "overview",
            "page_title": "Overview",
            "kpis": data["kpis"],
            "signups_json": json.dumps(data["signups_chart"]),
            "polls_json": json.dumps(data["polls_chart"]),
            "failed_emails": failed_emails,
            "pending_suggestions": pending_suggestions,
        },
    )


# 2. USERS
@require_GET
@superuser_required
def users_list(request):
    q = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "")
    method_filter = request.GET.get("method", "")

    qs = (
        User.objects.select_related("profile")
        .annotate(group_count=Count("tea_memberships", filter=Q(tea_memberships__active=True), distinct=True))
        .order_by("-date_joined")
    )
    if q:
        qs = qs.filter(Q(email__icontains=q) | Q(username__icontains=q) | Q(profile__display_name__icontains=q))
    if status_filter == "active":
        qs = qs.filter(is_active=True)
    elif status_filter == "disabled":
        qs = qs.filter(is_active=False)
    if method_filter in ("google", "email_code"):
        qs = qs.filter(profile__auth_method=method_filter)

    if request.GET.get("export") == "csv":
        log_superadmin_action(request.user, "export_users_csv")
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="chairound-users.csv"'
        writer = csv.writer(resp)
        writer.writerow(["ID", "Name", "Email", "Auth Method", "Joined", "Last Login", "Groups", "Active"])
        for u in qs.iterator():
            prof = getattr(u, "profile", None)
            writer.writerow([
                u.id,
                prof.display_name if prof else u.username,
                u.email,
                prof.auth_method if prof else "email_code",
                u.date_joined.isoformat(),
                u.last_login.isoformat() if u.last_login else "",
                u.group_count,
                u.is_active,
            ])
        return resp

    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "analytics/users.html",
        {
            "active_tab": "users",
            "page_title": "Users",
            "page_obj": page_obj,
            "q": q,
            "status_filter": status_filter,
            "method_filter": method_filter,
        },
    )


@superuser_required
def user_detail(request, user_id: int):
    target_user = get_object_or_404(User, id=user_id)
    profile = get_or_create_profile(target_user)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "toggle_active" and target_user.id != request.user.id:
            target_user.is_active = not target_user.is_active
            target_user.save(update_fields=["is_active"])
            log_superadmin_action(
                request.user,
                "user_status_changed",
                "User",
                target_user.id,
                f"is_active={target_user.is_active}",
            )
        elif action == "force_logout":
            for s in Session.objects.all():
                data = s.get_decoded()
                if str(data.get("_auth_user_id")) == str(target_user.id):
                    s.delete()
            log_superadmin_action(request.user, "force_logout", "User", target_user.id)
        return redirect("analytics:user_detail", user_id=target_user.id)

    memberships = target_user.tea_memberships.select_related("group").all()
    votes_count = Vote.objects.filter(member__user=target_user).count()
    fronted_count = Bill.objects.filter(payer__user=target_user).count()

    return render(
        request,
        "analytics/user_detail.html",
        {
            "active_tab": "users",
            "page_title": f"User: {profile.name}",
            "target_user": target_user,
            "profile": profile,
            "masked_upi": mask_upi(profile.upi_id),
            "memberships": memberships,
            "votes_count": votes_count,
            "fronted_count": fronted_count,
        },
    )


# 3. GROUPS
@require_GET
@superuser_required
def groups_list(request):
    q = request.GET.get("q", "").strip()
    today = timezone.localdate()
    month_start = today.replace(day=1)

    qs = (
        Group.objects.select_related("created_by")
        .annotate(
            member_count=Count("memberships", filter=Q(memberships__active=True), distinct=True),
            schedule_count=Count("schedules", distinct=True),
            polls_month=Count("polls", filter=Q(polls__date__gte=month_start), distinct=True),
            billed_total=Sum("bills__total_amount"),
            last_activity=Max("polls__created_at"),
        )
        .order_by("-created_at")
    )
    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(name__icontains=q))

    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "analytics/rooms.html",
        {
            "active_tab": "groups",
            "page_title": "Groups",
            "page_obj": page_obj,
            "query": q,
        },
    )


@superuser_required
def group_detail(request, code: str):
    group = get_object_or_404(Group, code=code.upper())

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "toggle_group_active":
            group.is_active = not group.is_active
            group.save(update_fields=["is_active"])
            log_superadmin_action(
                request.user, "toggle_group_active", "Group", group.code, f"is_active={group.is_active}"
            )
        return redirect("analytics:room_detail", code=group.code)

    members = group.memberships.filter(active=True).select_related("user__profile")
    schedules = group.schedules.all()
    cycle = get_or_create_active_cycle(group)
    recent_polls = group.polls.select_related("schedule", "payer_pick__member__user__profile").order_by("-date")[:15]
    private_shops = Shop.objects.filter(group=group, is_deleted=False)
    private_items = Item.objects.filter(group=group, is_deleted=False).select_related("shop")

    return render(
        request,
        "analytics/room_detail.html",
        {
            "active_tab": "groups",
            "page_title": f"Group: {group.name}",
            "group": group,
            "participants": members,
            "schedules": schedules,
            "cycle": cycle,
            "polls": recent_polls,
            "private_shops": private_shops,
            "private_items": private_items,
        },
    )


# 4. CATALOG (Common Shops, Common Products, CSV Import/Export, Private Browser)
@superuser_required
def catalog(request):
    tab = request.GET.get("tab", "products")
    shop_filter = request.GET.get("shop", "")
    cat_filter = request.GET.get("category", "")
    csv_report = None

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_common_shop":
            name = sanitize_text(request.POST.get("name", ""), max_length=80)
            city_area = sanitize_text(request.POST.get("city_area", ""), max_length=100)
            note = sanitize_text(request.POST.get("note", ""), max_length=200)
            if name:
                sh = Shop.objects.create(group=None, name=name, city_area=city_area, note=note, active=True)
                log_superadmin_action(request.user, "create_common_shop", "Shop", sh.id, name)
        elif action == "toggle_common_shop":
            sh = get_object_or_404(Shop, id=int(request.POST.get("shop_id", 0)), group__isnull=True)
            sh.active = not sh.active
            sh.save(update_fields=["active"])
            log_superadmin_action(request.user, "toggle_common_shop", "Shop", sh.id, f"active={sh.active}")
        elif action == "delete_common_shop":
            sh = get_object_or_404(Shop, id=int(request.POST.get("shop_id", 0)), group__isnull=True)
            sh.is_deleted = True
            sh.active = False
            sh.save(update_fields=["is_deleted", "active"])
            log_superadmin_action(request.user, "soft_delete_common_shop", "Shop", sh.id, sh.name)
        elif action == "create_common_item":
            sh = get_object_or_404(Shop, id=int(request.POST.get("shop_id", 0)), group__isnull=True)
            name = sanitize_text(request.POST.get("name", ""), max_length=80)
            cat = request.POST.get("category", Item.Category.TEA)
            try:
                price = Decimal(request.POST.get("price", "0"))
                if name and price >= 0:
                    it = Item.objects.create(shop=sh, group=None, name=name, category=cat, price=price, active=True)
                    log_superadmin_action(request.user, "create_common_item", "Item", it.id, name)
            except InvalidOperation:
                pass
        elif action == "bulk_items":
            ids = [int(i) for i in request.POST.getlist("item_ids") if i.isdigit()]
            op = request.POST.get("bulk_op")
            if ids and op in ("activate", "deactivate"):
                Item.objects.filter(id__in=ids, group__isnull=True).update(active=(op == "activate"))
                log_superadmin_action(request.user, f"bulk_{op}_items", "Item", ",".join(map(str, ids)))
        elif action == "csv_import":
            csv_text = request.POST.get("csv_text", "")
            if "csv_file" in request.FILES:
                csv_text = request.FILES["csv_file"].read().decode("utf-8", errors="ignore")
            commit = request.POST.get("commit") == "1"
            csv_report = preview_and_import_catalog_csv(csv_text, commit=commit)
            if commit and not csv_report["errors"]:
                log_superadmin_action(request.user, "csv_import_catalog", "Item", "", f"imported={csv_report['imported']}")

        if csv_report is None:
            return redirect(f"/{settings.DASHBOARD_URL_PREFIX}/catalog/?tab={tab}")

    if request.GET.get("export") == "csv":
        log_superadmin_action(request.user, "export_catalog_csv")
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="chairound-common-catalog.csv"'
        writer = csv.writer(resp)
        writer.writerow(["shop", "name", "category", "price", "active"])
        for it in Item.objects.filter(group__isnull=True, is_deleted=False).select_related("shop"):
            writer.writerow([it.shop.name, it.name, it.category, it.price, it.active])
        return resp

    common_shops = Shop.objects.filter(group__isnull=True, is_deleted=False)
    common_items = Item.objects.filter(group__isnull=True, is_deleted=False).select_related("shop")
    if shop_filter and shop_filter.isdigit():
        common_items = common_items.filter(shop_id=int(shop_filter))
    if cat_filter:
        common_items = common_items.filter(category=cat_filter)

    private_items = Item.objects.filter(group__isnull=False, is_deleted=False).select_related("shop", "group")[:100]

    return render(
        request,
        "analytics/catalog.html",
        {
            "active_tab": "catalog",
            "page_title": "Catalog",
            "tab": tab,
            "common_shops": common_shops,
            "common_items": common_items,
            "private_items": private_items,
            "categories": Item.Category.choices,
            "shop_filter": shop_filter,
            "cat_filter": cat_filter,
            "csv_report": csv_report,
        },
    )


# 5. SUGGESTIONS
@superuser_required
def suggestions_queue(request):
    if request.method == "POST":
        sug = get_object_or_404(CatalogSuggestion, id=int(request.POST.get("suggestion_id", 0)))
        decision = request.POST.get("decision")
        reason = sanitize_text(request.POST.get("reason", ""), max_length=255)

        if sug.status == CatalogSuggestion.Status.PENDING:
            if decision == "approve":
                edited_name = sanitize_text(request.POST.get("name", sug.name), max_length=80) or sug.name
                with transaction.atomic():
                    if sug.kind == CatalogSuggestion.Kind.SHOP:
                        Shop.objects.create(group=None, name=edited_name, note=sug.note, active=True)
                    else:
                        common_shop, _ = Shop.objects.get_or_create(
                            group=None,
                            name=sug.source_shop.name if sug.source_shop else "Common Chai",
                            defaults={"active": True},
                        )
                        try:
                            price = Decimal(request.POST.get("price", sug.price or "10.00"))
                        except InvalidOperation:
                            price = sug.price or Decimal("10.00")
                        Item.objects.create(
                            shop=common_shop,
                            group=None,
                            name=edited_name,
                            category=sug.category,
                            price=price,
                            active=True,
                        )
                    sug.status = CatalogSuggestion.Status.APPROVED
                    sug.reviewed_by = request.user
                    sug.reviewed_at = timezone.now()
                    sug.save()
                log_superadmin_action(request.user, "approve_suggestion", "CatalogSuggestion", sug.id, edited_name)
                if sug.submitted_by and sug.submitted_by.email:
                    queue_email(
                        sug.submitted_by.email,
                        f"ChaiRound: Your suggestion '{edited_name}' was approved!",
                        f"Great news! '{edited_name}' has been added to the common ChaiRound catalog.",
                        email_type="suggestion",
                    )
            elif decision == "reject":
                sug.status = CatalogSuggestion.Status.REJECTED
                sug.admin_reason = reason
                sug.reviewed_by = request.user
                sug.reviewed_at = timezone.now()
                sug.save()
                log_superadmin_action(request.user, "reject_suggestion", "CatalogSuggestion", sug.id, reason)
                if sug.submitted_by and sug.submitted_by.email:
                    queue_email(
                        sug.submitted_by.email,
                        f"ChaiRound: Update on your suggestion '{sug.name}'",
                        f"Your suggestion '{sug.name}' was not added to the common catalog.\nReason: {reason or 'Not specified'}",
                        email_type="suggestion",
                    )
        return redirect("analytics:suggestions")

    suggestions = CatalogSuggestion.objects.select_related("group", "submitted_by", "source_shop").all()
    return render(
        request,
        "analytics/suggestions.html",
        {
            "active_tab": "suggestions",
            "page_title": "Catalog Suggestions",
            "suggestions": suggestions,
        },
    )


# 6. POLLS & BILLS
@require_GET
@superuser_required
def polls_and_bills(request):
    status_filter = request.GET.get("status", "")
    q = request.GET.get("q", "").strip()
    qs = Poll.objects.select_related("group", "schedule", "payer_pick__member__user__profile", "bill").order_by("-date", "-opens_at")
    if status_filter in (Poll.Status.OPEN, Poll.Status.CLOSED, Poll.Status.SKIPPED):
        qs = qs.filter(status=status_filter)
    if q:
        qs = qs.filter(Q(group__name__icontains=q) | Q(group__code__icontains=q))

    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "analytics/polls.html",
        {
            "active_tab": "polls",
            "page_title": "Polls & Bills",
            "page_obj": page_obj,
            "status_filter": status_filter,
            "q": q,
        },
    )


# 7. ANALYTICS SUITE
@require_GET
@superuser_required
def analytics_suite(request):
    ctx = _date_context(request)
    suite = get_full_analytics_suite(ctx["start_dt"], ctx["end_dt"])
    return render(
        request,
        "analytics/suite.html",
        {
            **ctx,
            "active_tab": "analytics",
            "page_title": "Analytics",
            "suite": suite,
        },
    )


# 8. COMMUNICATION
@superuser_required
def communication(request):
    msg = ""
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_announcement":
            title = sanitize_text(request.POST.get("title", ""), max_length=120)
            body = sanitize_text(request.POST.get("message", ""), max_length=500)
            try:
                s_date = date.fromisoformat(request.POST.get("start_date", ""))
                e_date = date.fromisoformat(request.POST.get("end_date", ""))
            except ValueError:
                s_date = timezone.localdate()
                e_date = s_date + timedelta(days=7)
            if title and body:
                ann = Announcement.objects.create(
                    title=title, message=body, start_date=s_date, end_date=e_date, target_all=True, created_by=request.user
                )
                log_superadmin_action(request.user, "create_announcement", "Announcement", ann.id, title)
                msg = "Announcement published."
        elif action == "toggle_announcement":
            ann = get_object_or_404(Announcement, id=int(request.POST.get("ann_id", 0)))
            ann.active = not ann.active
            ann.save(update_fields=["active"])
        elif action == "send_mass_email":
            subject = sanitize_text(request.POST.get("subject", ""), max_length=120)
            body = request.POST.get("body", "").strip()
            audience = request.POST.get("audience", "test")
            if subject and body:
                if audience == "test":
                    queue_email(request.user.email or settings.EMAIL_HOST_USER, f"[TEST] {subject}", body, email_type="announcement")
                    msg = "Test email queued."
                elif audience == "admins":
                    emails = set(Membership.objects.filter(role=Membership.Role.ADMIN, active=True).values_list("user__email", flat=True))
                    for em in emails:
                        if em:
                            queue_email(em, subject, body, email_type="announcement")
                    log_superadmin_action(request.user, "mass_email_admins", "Email", "", f"count={len(emails)}")
                    msg = f"Queued email to {len(emails)} group admin(s)."
                elif audience == "all":
                    emails = set(User.objects.filter(is_active=True).exclude(email="").values_list("email", flat=True))
                    for em in emails:
                        queue_email(em, subject, body, email_type="announcement")
                    log_superadmin_action(request.user, "mass_email_all", "Email", "", f"count={len(emails)}")
                    msg = f"Queued email to {len(emails)} user(s)."

    announcements = Announcement.objects.all()[:20]
    return render(
        request,
        "analytics/communication.html",
        {
            "active_tab": "communication",
            "page_title": "Communication",
            "announcements": announcements,
            "msg": msg,
        },
    )


# 9. SYSTEM HEALTH
@require_GET
@superuser_required
def system_health(request):
    redis_ok = False
    if getattr(settings, "REDIS_URL", ""):
        try:
            cache.set("health_ping", "1", timeout=5)
            redis_ok = cache.get("health_ping") == "1"
        except Exception:
            redis_ok = False

    db_ok = False
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            db_ok = True
    except Exception:
        pass

    failed_emails = EmailLog.objects.filter(status="failed")[:20]
    return render(
        request,
        "analytics/health.html",
        {
            "active_tab": "health",
            "page_title": "System Health",
            "redis_ok": redis_ok,
            "redis_configured": bool(getattr(settings, "REDIS_URL", "")),
            "db_ok": db_ok,
            "email_backend": settings.EMAIL_BACKEND,
            "timezone": settings.TIME_ZONE,
            "failed_emails": failed_emails,
        },
    )


# 10. AUDIT LOG
@require_GET
@superuser_required
def audit_log_view(request):
    q = request.GET.get("q", "").strip()
    sa_logs = SuperadminAuditLog.objects.select_related("actor").all()
    grp_logs = AuditLog.objects.select_related("actor", "group").all()
    if q:
        sa_logs = sa_logs.filter(Q(action__icontains=q) | Q(detail__icontains=q))
        grp_logs = grp_logs.filter(Q(action__icontains=q) | Q(detail__icontains=q))

    return render(
        request,
        "analytics/audit.html",
        {
            "active_tab": "audit",
            "page_title": "Audit Log",
            "sa_logs": sa_logs[:100],
            "grp_logs": grp_logs[:100],
            "q": q,
        },
    )


# 11. SETTINGS
@superuser_required
def site_settings_view(request):
    cfg = SiteConfig.get_solo()
    saved = False
    if request.method == "POST":
        cfg.site_name = sanitize_text(request.POST.get("site_name", "ChaiRound"), max_length=60) or "ChaiRound"
        cfg.max_schedules_per_group = max(1, min(10, int(request.POST.get("max_schedules_per_group", 5) or 5)))
        cfg.max_groups_per_user = max(1, min(50, int(request.POST.get("max_groups_per_user", 10) or 10)))
        cfg.signups_open = bool(request.POST.get("signups_open"))
        cfg.maintenance_mode = bool(request.POST.get("maintenance_mode"))
        cfg.save()
        log_superadmin_action(request.user, "update_site_settings", "SiteConfig", 1)
        saved = True

    return render(
        request,
        "analytics/settings.html",
        {
            "active_tab": "settings",
            "page_title": "Settings",
            "cfg": cfg,
            "saved": saved,
        },
    )


# GLOBAL SEARCH
@require_GET
@superuser_required
def global_search(request):
    q = request.GET.get("q", "").strip()
    users = User.objects.filter(Q(email__icontains=q) | Q(profile__display_name__icontains=q))[:10] if q else []
    groups = Group.objects.filter(Q(name__icontains=q) | Q(code__icontains=q))[:10] if q else []
    shops = Shop.objects.filter(name__icontains=q, is_deleted=False)[:10] if q else []
    items = Item.objects.filter(name__icontains=q, is_deleted=False)[:10] if q else []
    return render(
        request,
        "analytics/search.html",
        {
            "page_title": f"Search: {q}",
            "q": q,
            "users": users,
            "groups": groups,
            "shops": shops,
            "items": items,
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
