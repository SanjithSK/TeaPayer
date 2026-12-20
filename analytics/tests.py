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
        self.prefix = settings.DASHBOARD_URL_PREFIX
        self.dashboard_urls = [
            f"/{self.prefix}/",
            f"/{self.prefix}/audience/",
            f"/{self.prefix}/rooms/",
            f"/{self.prefix}/popular/",
            f"/{self.prefix}/funnel/",
            f"/{self.prefix}/activity/",
            f"/{self.prefix}/activity/json/",
            f"/{self.prefix}/export/",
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
            self.assertEqual(resp["X-Robots-Tag"], "noindex, nofollow")
            self.assertEqual(resp["X-Frame-Options"], "DENY")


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
            "/",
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
        item = Item.objects.create(shop=shop, name="Chai", price=Decimal("10.00"))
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
