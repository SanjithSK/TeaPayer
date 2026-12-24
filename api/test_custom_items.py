from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from tea.models import Bill, BillLine, CustomOrderItem, Group, Item, Membership, Payment, Poll, Shop, Vote
from tea.poll_service import close_poll_and_finalize

User = get_user_model()


@pytest.fixture
def custom_env(db):
    u1 = User.objects.create_user(username="c_ramesh", email="c_ramesh@example.com")
    u2 = User.objects.create_user(username="c_suresh", email="c_suresh@example.com")
    u3 = User.objects.create_user(username="c_gopesh", email="c_gopesh@example.com")
    u1.profile.display_name = "Ramesh"
    u1.profile.save(update_fields=["display_name"])
    u2.profile.display_name = "Suresh"
    u2.profile.save(update_fields=["display_name"])
    u3.profile.display_name = "Gopesh"
    u3.profile.save(update_fields=["display_name"])

    g = Group.objects.create(name="Custom Chai", created_by=u1)
    m1 = Membership.objects.create(group=g, user=u1, role=Membership.Role.OWNER)
    m2 = Membership.objects.create(group=g, user=u2, role=Membership.Role.MEMBER)
    m3 = Membership.objects.create(group=g, user=u3, role=Membership.Role.MEMBER)
    shop = Shop.objects.create(group=g, name="Corner Tea")
    tea = Item.objects.create(shop=shop, group=g, name="Tea", category=Item.Category.TEA, price=Decimal("10.00"))
    poll = Poll.objects.create(
        group=g,
        shop=shop,
        date=timezone.localdate(),
        status=Poll.Status.OPEN,
        opens_at=timezone.now(),
        closes_at=timezone.now() + timedelta(minutes=30),
    )
    return {"group": g, "ramesh": m1, "suresh": m2, "gopesh": m3, "shop": shop, "tea": tea, "poll": poll}


@pytest.mark.django_db
def test_custom_item_on_open_poll_and_close_with_tbd_price(custom_env):
    g = custom_env["group"]
    ramesh = custom_env["ramesh"]
    suresh = custom_env["suresh"]
    poll = custom_env["poll"]
    tea = custom_env["tea"]

    Vote.objects.create(poll=poll, member=ramesh, item=tea, quantity=1)

    c_suresh = APIClient()
    c_suresh.force_authenticate(user=suresh.user)
    res = c_suresh.post(
        f"/api/v1/groups/{g.code}/polls/{poll.id}/custom-items/",
        {"name": "Bun Maska", "quantity": 1, "price": None},
        format="json",
    )
    assert res.status_code == 201
    st = res.json()["poll_state"]
    assert st["voted_count"] == 2
    summary_names = [row["name"] for row in st["order_summary"]["items"]]
    assert "Bun Maska" in summary_names
    suresh_row = next(m for m in st["members"] if m["id"] == suresh.id)
    assert "Bun Maska" in suresh_row["choice"]
    assert "TBD" in suresh_row["choice"]

    # Closing poll includes Suresh even though they only ordered a custom item
    pick, bill = close_poll_and_finalize(poll)
    assert pick is not None and bill is not None
    s_line = BillLine.objects.get(bill=bill, member=suresh)
    assert s_line.has_unpriced_items is True
    assert s_line.amount == Decimal("0")


@pytest.mark.django_db
def test_custom_item_on_closed_split_and_price_permissions(custom_env):
    g = custom_env["group"]
    ramesh = custom_env["ramesh"]
    suresh = custom_env["suresh"]
    gopesh = custom_env["gopesh"]
    poll = custom_env["poll"]
    tea = custom_env["tea"]

    Vote.objects.create(poll=poll, member=ramesh, item=tea, quantity=1)
    Vote.objects.create(poll=poll, member=suresh, item=tea, quantity=1)
    pick, bill = close_poll_and_finalize(poll)
    assert bill is not None

    # Gopesh (who wasn't even in the original poll) can add a custom item on the closed split
    c_gopesh = APIClient()
    c_gopesh.force_authenticate(user=gopesh.user)
    r_add = c_gopesh.post(
        f"/api/v1/bills/{bill.id}/custom-items/",
        {"name": "Osmania Biscuit", "quantity": 2, "price": None},
        format="json",
    )
    assert r_add.status_code == 201
    ci_id = r_add.json()["lines"][-1]["custom_items"][0]["id"]
    g_line = BillLine.objects.get(bill=bill, member=gopesh)
    assert g_line.has_unpriced_items is True
    assert g_line.amount == Decimal("0")

    # Suresh (another regular member, not payer or admin) cannot update Gopesh's price
    c_suresh = APIClient()
    c_suresh.force_authenticate(user=suresh.user)
    if bill.payer_id != suresh.id:
        r_denied = c_suresh.patch(
            f"/api/v1/bills/{bill.id}/custom-items/{ci_id}/",
            {"price": "15"},
            format="json",
        )
        assert r_denied.status_code == 403

    # Gopesh can update their own price before it is confirmed paid
    r_upd = c_gopesh.patch(
        f"/api/v1/bills/{bill.id}/custom-items/{ci_id}/",
        {"price": "15"},
        format="json",
    )
    assert r_upd.status_code == 200
    g_line.refresh_from_db()
    bill.refresh_from_db()
    assert g_line.has_unpriced_items is False
    assert g_line.amount == Decimal("30")
    assert bill.total_amount == Decimal("50.00")

    # Once confirmed paid, Gopesh can no longer edit price, but payer/admin still can
    pay = g_line.payment
    pay.status = Payment.Status.CONFIRMED
    pay.save(update_fields=["status"])

    r_after_paid = c_gopesh.patch(
        f"/api/v1/bills/{bill.id}/custom-items/{ci_id}/",
        {"price": "20"},
        format="json",
    )
    assert r_after_paid.status_code == 403

    c_admin = APIClient()
    c_admin.force_authenticate(user=ramesh.user)
    r_admin_upd = c_admin.patch(
        f"/api/v1/bills/{bill.id}/custom-items/{ci_id}/",
        {"price": "20"},
        format="json",
    )
    assert r_admin_upd.status_code == 200
    g_line.refresh_from_db()
    assert g_line.amount == Decimal("40")
