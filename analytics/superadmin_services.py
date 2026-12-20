import csv
import io
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from tea.models import (
    Bill,
    BillLine,
    CatalogSuggestion,
    Group,
    GroupItemPrice,
    Item,
    PayerPick,
    Payment,
    Poll,
    Shop,
    Vote,
)
from .models import EmailLog, SuperadminAuditLog

User = get_user_model()


def mask_upi(upi_id: str) -> str:
    if not upi_id:
        return "-"
    if len(upi_id) <= 3:
        return "***"
    return "***" + upi_id[-3:]


def log_superadmin_action(actor, action: str, target_type: str = "", target_id: str = "", detail: str = "") -> None:
    SuperadminAuditLog.objects.create(
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        detail=detail,
    )


def get_superadmin_overview(start_dt, end_dt) -> dict[str, Any]:
    cache_key = f"sa:overview:{start_dt.isoformat()}:{end_dt.isoformat()}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    today = timezone.localdate()
    month_start = today.replace(day=1)

    total_users = User.objects.count()
    new_users = User.objects.filter(date_joined__gte=start_dt, date_joined__lt=end_dt).count()
    active_groups = Group.objects.filter(is_active=True).count()
    polls_today = Poll.objects.filter(date=today).count()

    polls_period = Poll.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
    total_possible_votes = sum(p.group.memberships.filter(active=True).count() for p in polls_period.select_related("group"))
    actual_votes = Vote.objects.filter(poll__in=polls_period).count()
    participation_rate = round((actual_votes / total_possible_votes) * 100, 1) if total_possible_votes else 0.0

    month_billed = Bill.objects.filter(poll__date__gte=month_start).aggregate(s=Sum("total_amount"))["s"] or Decimal("0.00")
    total_payments = Payment.objects.filter(bill_line__bill__poll__date__gte=month_start).count()
    confirmed_payments = Payment.objects.filter(bill_line__bill__poll__date__gte=month_start, status=Payment.Status.CONFIRMED).count()
    confirm_rate = round((confirmed_payments / total_payments) * 100, 1) if total_payments else 0.0

    signups_series = list(
        User.objects.filter(date_joined__gte=start_dt, date_joined__lt=end_dt)
        .annotate(day=TruncDate("date_joined"))
        .values("day")
        .annotate(count=Count("id"))
        .order_by("day")
    )
    polls_series = list(
        Poll.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(count=Count("id"))
        .order_by("day")
    )

    result = {
        "kpis": [
            {"label": "Total users", "value": total_users},
            {"label": "New users", "value": new_users},
            {"label": "Active groups", "value": active_groups},
            {"label": "Polls today", "value": polls_today},
            {"label": "Participation rate", "value": f"{participation_rate}%"},
            {"label": "Billed this month", "value": f"Rs.{month_billed}"},
            {"label": "Payment confirmation", "value": f"{confirm_rate}%"},
        ],
        "signups_chart": {
            "labels": [r["day"].isoformat() for r in signups_series],
            "values": [r["count"] for r in signups_series],
        },
        "polls_chart": {
            "labels": [r["day"].isoformat() for r in polls_series],
            "values": [r["count"] for r in polls_series],
        },
    }
    cache.set(cache_key, result, timeout=60)
    return result


def preview_and_import_catalog_csv(csv_text: str, commit: bool = False) -> dict[str, Any]:
    """
    Validate CSV rows (shop, name, category, price).
    If commit=False, returns preview + errors. If commit=True, imports atomically
    only when there are zero errors (no partial writes!).
    """
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    required_cols = {"shop", "name", "category", "price"}
    if not reader.fieldnames or not required_cols.issubset({f.strip().lower() for f in reader.fieldnames}):
        return {"rows": [], "errors": ["CSV must have headers: shop, name, category, price."], "imported": 0}

    parsed_rows = []
    errors = []
    valid_categories = dict(Item.Category.choices)

    for idx, raw in enumerate(reader, start=2):
        row = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        shop_name = row.get("shop", "")
        item_name = row.get("name", "")
        cat = row.get("category", "tea").lower()
        price_str = row.get("price", "")

        if not shop_name or not item_name:
            errors.append(f"Row {idx}: shop and name are required.")
            continue
        if cat not in valid_categories:
            errors.append(f"Row {idx}: invalid category '{cat}' (use tea, coffee, snacks, other).")
            continue
        try:
            price = Decimal(price_str)
            if price < 0:
                raise InvalidOperation()
        except InvalidOperation:
            errors.append(f"Row {idx}: invalid price '{price_str}'.")
            continue

        parsed_rows.append({"shop": shop_name, "name": item_name, "category": cat, "price": price})

    imported = 0
    if commit and not errors and parsed_rows:
        with transaction.atomic():
            for r in parsed_rows:
                shop, _ = Shop.objects.get_or_create(
                    group=None, name=r["shop"], defaults={"active": True}
                )
                Item.objects.update_or_create(
                    shop=shop,
                    group=None,
                    name=r["name"],
                    defaults={"category": r["category"], "price": r["price"], "active": True, "is_deleted": False},
                )
                imported += 1

    return {"rows": parsed_rows, "errors": errors, "imported": imported}


def get_full_analytics_suite(start_dt, end_dt) -> dict[str, Any]:
    cache_key = f"sa:suite:{start_dt.isoformat()}:{end_dt.isoformat()}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    from accounts.models import UserProfile

    # Growth
    total_users = User.objects.count()
    new_users = User.objects.filter(date_joined__gte=start_dt, date_joined__lt=end_dt).count()
    google_users = UserProfile.objects.filter(auth_method="google").count()
    otp_users = UserProfile.objects.filter(auth_method="email_code").count()
    new_groups = Group.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt).count()

    # Engagement
    polls_qs = Poll.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
    polls_count = polls_qs.count()
    votes_qs = Vote.objects.filter(updated_at__gte=start_dt, updated_at__lt=end_dt)
    votes_count = votes_qs.count()
    avg_votes = round(votes_count / polls_count, 2) if polls_count else 0.0
    schedule_breakdown = list(
        polls_qs.values("schedule__name").annotate(count=Count("id")).order_by("-count")[:10]
    )

    # Retention / Group activation (>= 5 polls in first 14 days)
    all_groups = Group.objects.all()
    activated = 0
    for g in all_groups:
        cutoff = g.created_at + timedelta(days=14)
        if g.polls.filter(created_at__lte=cutoff).count() >= 5:
            activated += 1
    activation_rate = round((activated / all_groups.count()) * 100, 1) if all_groups.exists() else 0.0

    # Menu insights
    top_items = list(
        votes_qs.filter(is_skip=False, item__isnull=False)
        .values("item__name", "item__group_id")
        .annotate(count=Count("id"))
        .order_by("-count")[:10]
    )
    top_shops = list(
        polls_qs.filter(shop__isnull=False).values("shop__name").annotate(count=Count("id")).order_by("-count")[:10]
    )
    override_groups = GroupItemPrice.objects.values("group").distinct().count()

    # Money
    bills_qs = Bill.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
    total_billed = bills_qs.aggregate(s=Sum("total_amount"))["s"] or Decimal("0.00")
    avg_bill = bills_qs.aggregate(a=Avg("total_amount"))["a"] or Decimal("0.00")
    outstanding_dues = (
        Payment.objects.filter(status__in=[Payment.Status.PENDING, Payment.Status.MARKED_PAID])
        .aggregate(s=Sum("bill_line__amount"))["s"]
        or Decimal("0.00")
    )

    # Rotation health
    picks_by_kind = list(
        PayerPick.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        .values("kind")
        .annotate(count=Count("id"))
    )

    # Email
    email_stats = list(
        EmailLog.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        .values("email_type", "status")
        .annotate(count=Count("id"))
        .order_by("email_type")
    )

    data = {
        "growth": {
            "total_users": total_users,
            "new_users": new_users,
            "google_users": google_users,
            "otp_users": otp_users,
            "new_groups": new_groups,
        },
        "engagement": {
            "polls_count": polls_count,
            "votes_count": votes_count,
            "avg_votes": avg_votes,
            "schedule_breakdown": schedule_breakdown,
        },
        "retention": {
            "group_activation_rate": activation_rate,
            "activated_groups": activated,
            "total_groups": all_groups.count(),
        },
        "menu": {
            "top_items": top_items,
            "top_shops": top_shops,
            "override_groups": override_groups,
        },
        "money": {
            "total_billed": str(total_billed),
            "avg_bill": str(round(Decimal(avg_bill), 2)),
            "outstanding_dues": str(outstanding_dues),
        },
        "rotation": {"picks_by_kind": picks_by_kind},
        "email": {"stats": email_stats},
    }
    cache.set(cache_key, data, timeout=60)
    return data
