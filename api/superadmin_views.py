import csv
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import Count, Max, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from accounts.services import get_or_create_profile
from analytics.dashboard_services import resolve_date_range
from analytics.models import Announcement, EmailLog, SiteConfig, SuperadminAuditLog
from analytics.superadmin_services import (
    get_full_analytics_suite,
    get_superadmin_overview,
    log_superadmin_action,
    mask_upi,
    preview_and_import_catalog_csv,
)
from core.email_service import queue_email
from core.utils import sanitize_text
from tea.models import (
    AuditLog,
    Bill,
    CatalogSuggestion,
    Group,
    Item,
    Membership,
    Poll,
    Shop,
    Vote,
)
from .permissions import IsSuperuser

User = get_user_model()


@api_view(["GET"])
@permission_classes([IsSuperuser])
def sa_overview_api(request):
    s_dt, e_dt, _, _, range_key = resolve_date_range(
        request.GET.get("range", "30d"),
        request.GET.get("start", ""),
        request.GET.get("end", ""),
    )
    data = get_superadmin_overview(s_dt, e_dt)
    data["range_key"] = range_key
    data["failed_emails"] = EmailLog.objects.filter(status="failed").count()
    data["pending_suggestions"] = CatalogSuggestion.objects.filter(
        status=CatalogSuggestion.Status.PENDING
    ).count()
    return Response(data)


@api_view(["GET"])
@permission_classes([IsSuperuser])
def sa_users_api(request):
    q = request.GET.get("q", "").strip()
    status_f = request.GET.get("status", "")
    method_f = request.GET.get("method", "")

    qs = (
        User.objects.select_related("profile")
        .annotate(group_count=Count("tea_memberships", filter=Q(tea_memberships__active=True), distinct=True))
        .order_by("-date_joined")
    )
    if q:
        qs = qs.filter(Q(email__icontains=q) | Q(username__icontains=q) | Q(profile__display_name__icontains=q))
    if status_f == "active":
        qs = qs.filter(is_active=True)
    elif status_f == "disabled":
        qs = qs.filter(is_active=False)
    if method_f in ("google", "email_code"):
        qs = qs.filter(profile__auth_method=method_f)

    if request.GET.get("export") == "csv":
        log_superadmin_action(request.user, "export_users_csv")
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="chairound-users.csv"'
        w = csv.writer(resp)
        w.writerow(["ID", "Name", "Email", "Method", "Joined", "Groups", "Active"])
        for u in qs.iterator():
            prof = getattr(u, "profile", None)
            w.writerow([u.id, prof.display_name if prof else u.username, u.email, prof.auth_method if prof else "email_code", u.date_joined.isoformat(), u.group_count, u.is_active])
        return resp

    return Response(
        [
            {
                "id": u.id,
                "name": getattr(getattr(u, "profile", None), "display_name", "") or u.username,
                "email": u.email,
                "auth_method": getattr(getattr(u, "profile", None), "auth_method", "email_code"),
                "date_joined": u.date_joined.isoformat(),
                "last_login": u.last_login.isoformat() if u.last_login else None,
                "group_count": u.group_count,
                "is_active": u.is_active,
            }
            for u in qs[:200]
        ]
    )


@api_view(["GET", "POST"])
@permission_classes([IsSuperuser])
def sa_user_detail_api(request, user_id: int):
    target = get_object_or_404(User, id=user_id)
    prof = get_or_create_profile(target)

    if request.method == "POST":
        action = request.data.get("action")
        if action == "toggle_active" and target.id != request.user.id:
            target.is_active = not target.is_active
            target.save(update_fields=["is_active"])
            log_superadmin_action(request.user, "user_status_changed", "User", target.id, f"is_active={target.is_active}")
        elif action == "edit_user":
            if "name" in request.data:
                prof.display_name = sanitize_text(request.data.get("name", ""), max_length=50)
            if "upi_id" in request.data:
                prof.upi_id = sanitize_text(request.data.get("upi_id", ""), max_length=100)
            prof.save(update_fields=["display_name", "upi_id"])
            if "email" in request.data and request.data.get("email"):
                target.email = sanitize_text(request.data.get("email", ""), max_length=254).lower()
                target.save(update_fields=["email"])
            if "is_active" in request.data and target.id != request.user.id:
                target.is_active = bool(request.data.get("is_active"))
                target.save(update_fields=["is_active"])
            log_superadmin_action(request.user, "user_edited", "User", target.id, prof.display_name)
        elif action == "force_logout":
            for s in Session.objects.all():
                if str(s.get_decoded().get("_auth_user_id")) == str(target.id):
                    s.delete()
            log_superadmin_action(request.user, "force_logout", "User", target.id)

    return Response(
        {
            "id": target.id,
            "name": prof.name,
            "email": target.email,
            "upi_id": prof.upi_id,
            "masked_upi": mask_upi(prof.upi_id),
            "auth_method": prof.auth_method,
            "is_active": target.is_active,
            "votes_count": Vote.objects.filter(member__user=target).count(),
            "fronted_count": Bill.objects.filter(payer__user=target).count(),
            "groups": [
                {"code": m.group.code, "name": m.group.name, "role": m.role, "active": m.active}
                for m in target.tea_memberships.select_related("group").all()
            ],
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsSuperuser])
def sa_groups_api(request):
    if request.method == "POST" and request.data.get("action") == "toggle_active":
        g = get_object_or_404(Group, code=request.data.get("code", "").upper())
        g.is_active = not g.is_active
        g.save(update_fields=["is_active"])
        log_superadmin_action(request.user, "toggle_group_active", "Group", g.code, f"is_active={g.is_active}")

    q = request.GET.get("q", "").strip()
    month_start = timezone.localdate().replace(day=1)
    qs = Group.objects.annotate(
        member_count=Count("memberships", filter=Q(memberships__active=True), distinct=True),
        schedule_count=Count("schedules", distinct=True),
        polls_month=Count("polls", filter=Q(polls__date__gte=month_start), distinct=True),
        billed_total=Sum("bills__total_amount"),
    ).order_by("-created_at")
    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(name__icontains=q))

    return Response(
        [
            {
                "code": g.code,
                "name": g.name,
                "member_count": g.member_count,
                "schedule_count": g.schedule_count,
                "polls_month": g.polls_month,
                "billed_total": str(g.billed_total or "0.00"),
                "is_active": g.is_active,
                "rotation_scope": g.rotation_scope,
            }
            for g in qs[:200]
        ]
    )


@api_view(["GET", "POST"])
@permission_classes([IsSuperuser])
def sa_catalog_api(request):
    if request.method == "POST":
        action = request.data.get("action")
        if action == "create_shop":
            sh = Shop.objects.create(group=None, name=sanitize_text(request.data.get("name", ""), max_length=80), city_area=sanitize_text(request.data.get("city_area", ""), max_length=100))
            log_superadmin_action(request.user, "create_common_shop", "Shop", sh.id, sh.name)
        elif action == "edit_shop":
            sh = get_object_or_404(Shop, id=int(request.data.get("shop_id")))
            sh.name = sanitize_text(request.data.get("name", sh.name), max_length=80) or sh.name
            sh.city_area = sanitize_text(request.data.get("city_area", sh.city_area), max_length=100)
            sh.active = bool(request.data.get("active", sh.active))
            sh.save(update_fields=["name", "city_area", "active"])
            log_superadmin_action(request.user, "edit_shop", "Shop", sh.id, sh.name)
        elif action == "delete_shop":
            sh = get_object_or_404(Shop, id=int(request.data.get("shop_id")))
            sh.is_deleted = True
            sh.active = False
            sh.save(update_fields=["is_deleted", "active"])
            log_superadmin_action(request.user, "delete_shop", "Shop", sh.id, sh.name)
        elif action == "create_item":
            sh = get_object_or_404(Shop, id=int(request.data.get("shop_id")))
            it = Item.objects.create(shop=sh, group=sh.group, name=sanitize_text(request.data.get("name", ""), max_length=80), category=request.data.get("category", "tea"), price=Decimal(str(request.data.get("price", "0"))))
            log_superadmin_action(request.user, "create_common_item", "Item", it.id, it.name)
        elif action == "edit_item":
            it = get_object_or_404(Item, id=int(request.data.get("item_id")))
            it.name = sanitize_text(request.data.get("name", it.name), max_length=80) or it.name
            it.price = Decimal(str(request.data.get("price", it.price)))
            it.category = request.data.get("category", it.category)
            it.active = bool(request.data.get("active", it.active))
            it.save(update_fields=["name", "price", "category", "active"])
            log_superadmin_action(request.user, "edit_item", "Item", it.id, f"{it.name} Rs.{it.price}")
        elif action == "toggle_item":
            it = get_object_or_404(Item, id=int(request.data.get("item_id")))
            it.active = not it.active
            it.save(update_fields=["active"])
            log_superadmin_action(request.user, "toggle_item", "Item", it.id, f"active={it.active}")
        elif action == "delete_item":
            it = get_object_or_404(Item, id=int(request.data.get("item_id")))
            it.is_deleted = True
            it.active = False
            it.save(update_fields=["is_deleted", "active"])
            log_superadmin_action(request.user, "delete_item", "Item", it.id, it.name)
        elif action == "bulk_items":
            ids = request.data.get("item_ids") or []
            active = request.data.get("bulk_op") == "activate"
            Item.objects.filter(id__in=ids, group__isnull=True).update(active=active)
            log_superadmin_action(request.user, "bulk_items", "Item", ",".join(map(str, ids)))
        elif action == "csv_import":
            report = preview_and_import_catalog_csv(request.data.get("csv_text", ""), commit=bool(request.data.get("commit")))
            if request.data.get("commit") and not report["errors"]:
                log_superadmin_action(request.user, "csv_import_catalog", "Item", "", f"imported={report['imported']}")
            return Response(report)

    if request.GET.get("export") == "csv":
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="chairound-common-catalog.csv"'
        w = csv.writer(resp)
        w.writerow(["shop", "name", "category", "price", "active"])
        for it in Item.objects.filter(group__isnull=True, is_deleted=False).select_related("shop"):
            w.writerow([it.shop.name, it.name, it.category, it.price, it.active])
        return resp

    return Response(
        {
            "shops": [{"id": s.id, "name": s.name, "city_area": s.city_area, "active": s.active, "is_common": True} for s in Shop.objects.filter(group__isnull=True, is_deleted=False)],
            "private_shops": [{"id": s.id, "name": s.name, "group_name": s.group.name, "city_area": s.city_area, "active": s.active, "is_common": False} for s in Shop.objects.filter(group__isnull=False, is_deleted=False).select_related("group")],
            "items": [{"id": i.id, "shop_id": i.shop_id, "shop_name": i.shop.name, "name": i.name, "category": i.category, "price": str(i.price), "active": i.active} for i in Item.objects.filter(group__isnull=True, is_deleted=False).select_related("shop")],
            "private_items": [{"id": i.id, "shop_id": i.shop_id, "group_name": i.group.name, "shop_name": i.shop.name, "name": i.name, "category": i.category, "price": str(i.price), "active": i.active} for i in Item.objects.filter(group__isnull=False, is_deleted=False).select_related("shop", "group")[:200]],
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsSuperuser])
def sa_suggestions_api(request):
    if request.method == "POST":
        sug = get_object_or_404(CatalogSuggestion, id=int(request.data.get("suggestion_id")))
        decision = request.data.get("decision")
        reason = sanitize_text(request.data.get("reason", ""), max_length=255)
        if sug.status == CatalogSuggestion.Status.PENDING:
            if decision == "approve":
                edited_name = sanitize_text(request.data.get("name", sug.name), max_length=80) or sug.name
                with transaction.atomic():
                    if sug.kind == CatalogSuggestion.Kind.SHOP:
                        Shop.objects.create(group=None, name=edited_name, note=sug.note, active=True)
                    else:
                        sh, _ = Shop.objects.get_or_create(group=None, name=sug.source_shop.name if sug.source_shop else "Common Chai", defaults={"active": True})
                        price = Decimal(str(request.data.get("price", sug.price or "10.00")))
                        Item.objects.create(shop=sh, group=None, name=edited_name, category=sug.category, price=price, active=True)
                    sug.status = CatalogSuggestion.Status.APPROVED
                    sug.reviewed_by = request.user
                    sug.reviewed_at = timezone.now()
                    sug.save()
                log_superadmin_action(request.user, "approve_suggestion", "CatalogSuggestion", sug.id, edited_name)
                if sug.submitted_by and sug.submitted_by.email:
                    queue_email(sug.submitted_by.email, f"ChaiRound: '{edited_name}' approved!", f"'{edited_name}' is now in the common catalog.", email_type="suggestion")
            elif decision == "reject":
                sug.status = CatalogSuggestion.Status.REJECTED
                sug.admin_reason = reason
                sug.reviewed_by = request.user
                sug.reviewed_at = timezone.now()
                sug.save()
                log_superadmin_action(request.user, "reject_suggestion", "CatalogSuggestion", sug.id, reason)
                if sug.submitted_by and sug.submitted_by.email:
                    queue_email(sug.submitted_by.email, f"ChaiRound: Update on '{sug.name}'", f"Rejected: {reason}", email_type="suggestion")

    return Response(
        [
            {
                "id": s.id,
                "kind": s.kind,
                "name": s.name,
                "category": s.category,
                "price": str(s.price) if s.price else None,
                "group_name": s.group.name,
                "status": s.status,
                "admin_reason": s.admin_reason,
            }
            for s in CatalogSuggestion.objects.select_related("group").all()[:100]
        ]
    )


@api_view(["GET", "POST"])
@permission_classes([IsSuperuser])
def sa_polls_api(request):
    if request.method == "POST":
        action = request.data.get("action")
        poll = get_object_or_404(Poll, id=int(request.data.get("poll_id")))
        if action == "toggle_delete":
            if poll.deleted_at:
                poll.deleted_at = None
                poll.deleted_by = None
                poll.save(update_fields=["deleted_at", "deleted_by"])
            else:
                poll.deleted_at = timezone.now()
                poll.deleted_by = request.user
                poll.save(update_fields=["deleted_at", "deleted_by"])
            log_superadmin_action(request.user, "poll_toggle_delete", "Poll", poll.id)
        elif action == "update_status":
            st = request.data.get("status")
            if st in dict(Poll.Status.choices):
                poll.status = st
                poll.save(update_fields=["status"])
                log_superadmin_action(request.user, "poll_status_changed", "Poll", poll.id, st)

    qs = Poll.objects.select_related("group", "schedule", "payer_pick__member__user__profile", "bill").order_by("-date", "-opens_at")[:200]
    return Response(
        [
            {
                "id": p.id,
                "date": p.date.isoformat(),
                "group_name": p.group.name,
                "group_code": p.group.code,
                "title": p.display_title,
                "kind": p.kind,
                "status": p.status,
                "deleted": p.deleted_at is not None,
                "payer": p.payer_pick.member.display_name if hasattr(p, "payer_pick") else None,
                "bill_id": p.bill.id if hasattr(p, "bill") else None,
                "bill_total": str(p.bill.total_amount) if hasattr(p, "bill") else None,
            }
            for p in qs
        ]
    )


@api_view(["GET"])
@permission_classes([IsSuperuser])
def sa_analytics_api(request):
    s_dt, e_dt, _, _, _ = resolve_date_range(request.GET.get("range", "30d"))
    return Response(get_full_analytics_suite(s_dt, e_dt))


@api_view(["GET", "POST"])
@permission_classes([IsSuperuser])
def sa_communication_api(request):
    if request.method == "POST":
        action = request.data.get("action")
        if action == "create_announcement":
            s_d = date.fromisoformat(request.data.get("start_date", timezone.localdate().isoformat()))
            e_d = date.fromisoformat(request.data.get("end_date", (timezone.localdate() + timedelta(days=7)).isoformat()))
            ann = Announcement.objects.create(
                title=sanitize_text(request.data.get("title", ""), max_length=120),
                message=sanitize_text(request.data.get("message", ""), max_length=500),
                start_date=s_d, end_date=e_d, target_all=True, created_by=request.user,
            )
            log_superadmin_action(request.user, "create_announcement", "Announcement", ann.id, ann.title)
        elif action == "send_mass_email":
            subj = sanitize_text(request.data.get("subject", ""), max_length=120)
            body = (request.data.get("body") or "").strip()
            aud = request.data.get("audience", "test")
            if aud == "test":
                queue_email(request.user.email or settings.EMAIL_HOST_USER, f"[TEST] {subj}", body, email_type="announcement")
            elif aud == "admins":
                for em in set(Membership.objects.filter(role=Membership.Role.ADMIN, active=True).values_list("user__email", flat=True)):
                    if em:
                        queue_email(em, subj, body, email_type="announcement")
                log_superadmin_action(request.user, "mass_email_admins")
            elif aud == "all":
                for em in set(User.objects.filter(is_active=True).exclude(email="").values_list("email", flat=True)):
                    queue_email(em, subj, body, email_type="announcement")
                log_superadmin_action(request.user, "mass_email_all")

    return Response(
        [
            {"id": a.id, "title": a.title, "message": a.message, "start_date": a.start_date.isoformat(), "end_date": a.end_date.isoformat(), "active": a.active}
            for a in Announcement.objects.all()[:25]
        ]
    )


@api_view(["GET"])
@permission_classes([IsSuperuser])
def sa_health_api(request):
    db_ok = False
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            db_ok = True
    except Exception:
        pass
    redis_ok = False
    if getattr(settings, "REDIS_URL", ""):
        try:
            cache.set("health_ping", "1", timeout=5)
            redis_ok = cache.get("health_ping") == "1"
        except Exception:
            pass
    return Response(
        {
            "db_ok": db_ok,
            "redis_configured": bool(getattr(settings, "REDIS_URL", "")),
            "redis_ok": redis_ok,
            "email_backend": settings.EMAIL_BACKEND,
            "timezone": settings.TIME_ZONE,
            "failed_emails": [
                {"recipient": e.recipient, "error": e.error_message, "created_at": e.created_at.isoformat()}
                for e in EmailLog.objects.filter(status="failed")[:20]
            ],
        }
    )


@api_view(["GET"])
@permission_classes([IsSuperuser])
def sa_audit_api(request):
    return Response(
        {
            "superadmin": [
                {"action": l.action, "target_type": l.target_type, "target_id": l.target_id, "detail": l.detail, "created_at": l.created_at.isoformat()}
                for l in SuperadminAuditLog.objects.all()[:100]
            ],
            "group_admin": [
                {"group": l.group.name, "action": l.action, "detail": l.detail, "created_at": l.created_at.isoformat()}
                for l in AuditLog.objects.select_related("group").all()[:100]
            ],
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsSuperuser])
def sa_settings_api(request):
    cfg = SiteConfig.get_solo()
    if request.method == "POST":
        cfg.site_name = sanitize_text(request.data.get("site_name", cfg.site_name), max_length=60) or "ChaiRound"
        cfg.max_schedules_per_group = max(1, min(10, int(request.data.get("max_schedules_per_group", 5))))
        cfg.max_groups_per_user = max(1, min(50, int(request.data.get("max_groups_per_user", 10))))
        cfg.signups_open = bool(request.data.get("signups_open", True))
        cfg.maintenance_mode = bool(request.data.get("maintenance_mode", False))
        cfg.save()
        log_superadmin_action(request.user, "update_site_settings", "SiteConfig", 1)
    return Response(
        {
            "site_name": cfg.site_name,
            "max_schedules_per_group": cfg.max_schedules_per_group,
            "max_groups_per_user": cfg.max_groups_per_user,
            "signups_open": cfg.signups_open,
            "maintenance_mode": cfg.maintenance_mode,
        }
    )
