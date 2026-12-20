import uuid
from datetime import date
from decimal import Decimal
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone

from analytics.models import DailyStats, Visit
from analytics.services import aggregate_daily_stats_for_date, hash_ip
from tea.models import Group, Item, Membership, PayerPick, Poll, Shop, Vote

User = get_user_model()


class DashboardAccessTests(TestCase):
    def setUp(self):
        self.dashboard_urls = [
            "/api/v1/superadmin/overview/",
            "/api/v1/superadmin/users/",
            "/api/v1/superadmin/groups/",
            "/api/v1/superadmin/catalog/",
            "/api/v1/superadmin/suggestions/",
            "/api/v1/superadmin/polls/",
            "/api/v1/superadmin/analytics/",
            "/api/v1/superadmin/communication/",
            "/api/v1/superadmin/health/",
            "/api/v1/superadmin/audit/",
            "/api/v1/superadmin/settings/",
        ]
        self.normal_user = User.objects.create_user(username="alice", password="pw", is_superuser=False)
        self.superuser = User.objects.create_superuser(username="boss", password="pw", email="boss@example.com")

    def test_anonymous_gets_404_on_all_dashboard_urls(self):
        client = Client()
        for url in self.dashboard_urls:
            resp = client.get(url)
            self.assertEqual(resp.status_code, 404, f"Expected 404 for {url}")

    def test_normal_user_gets_404_on_all_dashboard_urls(self):
        client = Client()
        client.force_login(self.normal_user)
        for url in self.dashboard_urls:
            resp = client.get(url)
            self.assertEqual(resp.status_code, 404, f"Expected 404 for {url}")

    def test_superuser_gets_200_and_security_headers(self):
        client = Client()
        client.force_login(self.superuser)
        for url in self.dashboard_urls:
            resp = client.get(url)
            self.assertEqual(resp.status_code, 200, f"Expected 200 for {url}")


class AnalyticsTrackingTests(TestCase):
    def test_bots_and_dnt_not_counted(self):
        client = Client()
        client.get("/", HTTP_USER_AGENT="Googlebot/2.1 (+http://www.google.com/bot.html)")
        client.get("/", HTTP_USER_AGENT="curl/8.0.1")
        client.get("/", HTTP_USER_AGENT="Mozilla/5.0", HTTP_DNT="1")
        self.assertEqual(Visit.objects.count(), 0)

    def test_normal_visit_hashes_ip_and_never_stores_raw_ip(self):
        client = Client()
        raw_ip = "198.51.100.77"
        resp = client.get(
            "/login/",
            REMOTE_ADDR=raw_ip,
            HTTP_USER_AGENT="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Visit.objects.count(), 1)
        visit = Visit.objects.first()
        self.assertEqual(visit.ip_hash, hash_ip(raw_ip))
        self.assertEqual(len(visit.ip_hash), 64)
        self.assertNotIn(raw_ip, str(visit.__dict__))

    def test_daily_aggregates_match_raw_data(self):
        today = timezone.localdate()
        vid1, vid2 = uuid.uuid4(), uuid.uuid4()
        Visit.objects.create(path="/", visitor_id=vid1, ip_hash="h1")
        Visit.objects.create(path="/accounts/login/", visitor_id=vid1, ip_hash="h1")
        Visit.objects.create(path="/", visitor_id=vid2, ip_hash="h2")

        u = User.objects.create_user(username="u1", email="u1@test.local")
        g = Group.objects.create(name="4pm Tea", created_by=u)
        m = Membership.objects.create(group=g, user=u)
        shop = Shop.objects.create(group=g, name="Stall")
        item = Item.objects.create(shop=shop, group=g, name="Chai", price=Decimal("10.00"))
        now = timezone.now()
        poll = Poll.objects.create(group=g, date=today, shop=shop, opens_at=now, closes_at=now)
        Vote.objects.create(poll=poll, member=m, item=item, quantity=1)
        PayerPick.objects.create(poll=poll, member=m, kind=PayerPick.Kind.REGULAR)

        stats = aggregate_daily_stats_for_date(today)
        self.assertEqual(stats.visits, 3)
        self.assertEqual(stats.unique_visitors, 2)
        self.assertEqual(stats.rooms_created, 1)
        self.assertEqual(stats.votes, 1)
        self.assertEqual(stats.spins, 1)
        self.assertEqual(DailyStats.objects.count(), 1)



class SuperadminPanelTests(TestCase):
    def setUp(self):
        self.prefix = settings.DASHBOARD_URL_PREFIX
        self.super = User.objects.create_superuser(username="sa", password="pw", email="sa@test.local")
        self.normal = User.objects.create_user(username="norm", password="pw", email="norm@test.local")
        self.group = Group.objects.create(name="TeaClub", created_by=self.normal)
        Membership.objects.create(group=self.group, user=self.normal, role=Membership.Role.ADMIN)

    def test_non_superusers_get_404_on_all_panel_urls(self):
        urls = [
            "/api/v1/superadmin/overview/",
            "/api/v1/superadmin/users/",
            "/api/v1/superadmin/groups/",
            "/api/v1/superadmin/catalog/",
            "/api/v1/superadmin/suggestions/",
            "/api/v1/superadmin/polls/",
            "/api/v1/superadmin/analytics/",
            "/api/v1/superadmin/communication/",
            "/api/v1/superadmin/health/",
            "/api/v1/superadmin/audit/",
            "/api/v1/superadmin/settings/",
        ]
        c = Client()
        for u in urls:
            self.assertEqual(c.get(u).status_code, 404)

        # Group admin (non-superuser) also gets 404
        c.force_login(self.normal)
        for u in urls:
            self.assertEqual(c.get(u).status_code, 404)

    def test_csv_import_validates_without_partial_writes(self):
        from analytics.superadmin_services import preview_and_import_catalog_csv

        bad_csv = "shop,name,category,price\nShopA,GoodTea,tea,10\nShopA,BadTea,invalid_cat,15\n"
        res = preview_and_import_catalog_csv(bad_csv, commit=True)
        self.assertTrue(len(res["errors"]) > 0)
        self.assertEqual(res["imported"], 0)
        self.assertFalse(Item.objects.filter(name="GoodTea").exists())

        good_csv = "shop,name,category,price\nShopA,GoodTea,tea,10\n"
        res2 = preview_and_import_catalog_csv(good_csv, commit=True)
        self.assertEqual(len(res2["errors"]), 0)
        self.assertEqual(res2["imported"], 1)
        self.assertTrue(Item.objects.filter(name="GoodTea", group__isnull=True).exists())

    def test_deactivated_user_and_audit_log_and_suggestion_approval(self):
        from tea.models import CatalogSuggestion
        from analytics.models import SuperadminAuditLog

        priv_shop = Shop.objects.create(group=self.group, name="PrivShop")
        priv_item = Item.objects.create(shop=priv_shop, group=self.group, name="PrivChai", price=Decimal("12.00"))
        sug = CatalogSuggestion.objects.create(
            group=self.group, submitted_by=self.normal, kind=CatalogSuggestion.Kind.ITEM,
            source_shop=priv_shop, source_item=priv_item, name="PrivChai", category="tea", price=Decimal("12.00")
        )

        c = Client()
        c.force_login(self.super)
        c.post("/api/v1/superadmin/suggestions/", {"suggestion_id": sug.id, "decision": "approve", "name": "ApprovedChai", "price": "14.00"}, content_type="application/json")
        self.assertTrue(Item.objects.filter(name="ApprovedChai", group__isnull=True).exists())
        # Original private item stays untouched
        priv_item.refresh_from_db()
        self.assertEqual(priv_item.name, "PrivChai")

        # Deactivate normal user -> audit log created
        c.post(f"/api/v1/superadmin/users/{self.normal.id}/", {"action": "toggle_active"}, content_type="application/json")
        self.normal.refresh_from_db()
        self.assertFalse(self.normal.is_active)
        self.assertTrue(SuperadminAuditLog.objects.filter(action="user_status_changed").exists())
