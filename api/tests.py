import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from accounts.services import create_and_send_login_code
from tea.models import Group, Membership

User = get_user_model()


@pytest.mark.django_db
def test_spa_auth_otp_and_session():
    client = APIClient()
    # Unauthenticated session returns 401
    r0 = client.get("/api/v1/auth/session/")
    assert r0.status_code == 401

    # Request + verify 6-digit code
    email = "spa_user@example.com"
    code = create_and_send_login_code(email, client_ip="127.0.0.1")
    r1 = client.post("/api/v1/auth/email-code/verify/", {"email": email, "code": code}, format="json")
    assert r1.status_code == 200
    assert r1.data["user"]["email"] == email

    # Authenticated session returns 200
    r2 = client.get("/api/v1/auth/session/")
    assert r2.status_code == 200
    assert r2.data["user"]["email"] == email


@pytest.mark.django_db
def test_idempotency_key_and_error_format():
    u = User.objects.create_user(username="u1", email="u1@example.com")
    client = APIClient()
    client.force_authenticate(user=u)

    # Validation error format
    bad = client.post("/api/v1/groups/", {"name": "x"}, format="json")
    assert bad.status_code == 400
    assert set(bad.data.keys()) == {"code", "detail", "fields"}

    # Idempotent group creation
    headers = {"HTTP_IDEMPOTENCY_KEY": "req-12345"}
    g1 = client.post("/api/v1/groups/", {"name": "Chai Club"}, format="json", **headers)
    g2 = client.post("/api/v1/groups/", {"name": "Chai Club"}, format="json", **headers)
    assert g1.status_code == 201
    assert g2.status_code == 201
    assert g1.data["code"] == g2.data["code"]
    assert Group.objects.filter(name="Chai Club").count() == 1


@pytest.mark.django_db
def test_group_isolation_and_superadmin_404():
    u1 = User.objects.create_user(username="m1", email="m1@example.com")
    u2 = User.objects.create_user(username="m2", email="m2@example.com")
    g = Group.objects.create(name="Secret Tea", created_by=u1)
    Membership.objects.create(group=g, user=u1, role=Membership.Role.ADMIN)

    c = APIClient()
    c.force_authenticate(user=u2)
    assert c.get(f"/api/v1/groups/{g.code}/today/").status_code == 404
    assert c.get("/api/v1/superadmin/overview/").status_code == 404

    # Superuser gets 200
    sa = User.objects.create_superuser(username="sa", email="sa@example.com", password="pw")
    c.force_authenticate(user=sa)
    assert c.get("/api/v1/superadmin/overview/").status_code == 200


@pytest.mark.django_db
def test_django_pages_render_and_dashboard_requires_superuser():
    from django.test import Client
    c = Client()
    r = c.get("/login/")
    assert r.status_code == 200
    assert b"ChaiRound" in r.content

    # Anonymous gets 404 on dashboard
    assert c.get("/dashboard/").status_code == 404

    # Superuser gets 200 with noindex header
    sa = User.objects.create_superuser(username="sa_page", email="sa_page@example.com", password="pw")
    c.force_login(sa)
    r_dash = c.get("/dashboard/")
    assert r_dash.status_code == 200
    assert r_dash["X-Robots-Tag"] == "noindex, nofollow"


@pytest.mark.django_db
def test_schedule_time_validation_and_today_setup_progress():
    u = User.objects.create_user(username="adm", email="adm@example.com")
    g = Group.objects.create(name="Office Tea", created_by=u)
    Membership.objects.create(group=g, user=u, role=Membership.Role.ADMIN)

    c = APIClient()
    c.force_authenticate(user=u)

    bad = c.post(
        f"/api/v1/groups/{g.code}/schedules/",
        {"action": "create", "name": "Bad", "open_time": "16:00", "auto_close_minutes": 5},
        format="json",
    )
    assert bad.status_code == 400
    assert "auto_close_minutes" in bad.json()["fields"]

    today_res = c.get(f"/api/v1/groups/{g.code}/today/")
    assert today_res.status_code == 200
    body = today_res.json()
    assert body["setup_progress"] == {
        "has_shop": False,
        "has_items": False,
        "has_schedule": False,
        "has_friends": False,
    }
