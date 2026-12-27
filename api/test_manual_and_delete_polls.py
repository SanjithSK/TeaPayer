from datetime import date, time, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from tea.billing import generate_bill_for_poll
from tea.models import Bill, CycleMember, Group, Item, Membership, PayerPick, Payment, Poll, PollSchedule, Shop, Vote
from tea.poll_service import create_poll_for_schedule
from tea.rotation import get_or_create_active_cycle, pick_payer_for_poll, rebuild_rotation
from tea.tasks import purge_deleted_polls

User = get_user_model()


@pytest.fixture
def poll_env(db):
    owner = User.objects.create_user(username="po_owner", email="po_owner@example.com")
    member = User.objects.create_user(username="po_member", email="po_member@example.com")
    outsider = User.objects.create_user(username="po_outsider", email="po_outsider@example.com")
    g = Group.objects.create(name="Adhoc Tea", created_by=owner)
    m_owner = Membership.objects.create(group=g, user=owner, role=Membership.Role.OWNER)
    m_member = Membership.objects.create(group=g, user=member, role=Membership.Role.MEMBER)
    shop = Shop.objects.create(group=g, name="Tapri")
    item = Item.objects.create(shop=shop, group=g, name="Chai", price=Decimal("15.00"))
    return {
        "owner": owner,
        "member": member,
        "outsider": outsider,
        "group": g,
        "m_owner": m_owner,
        "m_member": m_member,
        "shop": shop,
        "item": item,
    }


@pytest.mark.django_db
def test_manual_poll_permissions_and_5_per_day_limit(poll_env):
    g = poll_env["group"]
    cm, co, cout = APIClient(), APIClient(), APIClient()
    cm.force_authenticate(user=poll_env["member"])
    co.force_authenticate(user=poll_env["owner"])
    cout.force_authenticate(user=poll_env["outsider"])

    # Permissions
    assert cm.post(f"/api/v1/groups/{g.code}/polls/start-now/", {"name": "Tea"}, format="json").status_code == 403
    assert cout.post(f"/api/v1/groups/{g.code}/polls/start-now/", {"name": "Tea"}, format="json").status_code == 404

    # Up to 5 manual polls allowed per day
    created_ids = []
    for i in range(5):
        r = co.post(
            f"/api/v1/groups/{g.code}/polls/start-now/",
            {"name": f"Tea {i}", "duration": "until_close", "notify": False, "counts_toward_rotation": False},
            format="json",
        )
        assert r.status_code == 201
        created_ids.append(r.json()["poll_id"])

    # 6th is rate limited
    r6 = co.post(f"/api/v1/groups/{g.code}/polls/start-now/", {"name": "Tea 6"}, format="json")
    assert r6.status_code == 429

    # Member cannot delete
    assert cm.delete(f"/api/v1/polls/{created_ids[0]}/").status_code == 403


@pytest.mark.django_db
def test_manual_poll_without_rotation_leaves_turn_order_untouched(poll_env):
    g = poll_env["group"]
    m_owner = poll_env["m_owner"]
    m_member = poll_env["m_member"]
    item = poll_env["item"]

    poll = Poll.objects.create(
        group=g,
        kind=Poll.Kind.MANUAL,
        title="Bonus Chai",
        counts_toward_rotation=False,
        date=date(2026, 12, 23),
        opens_at=timezone.now(),
        closes_at=timezone.now() + timedelta(minutes=30),
        status=Poll.Status.CLOSED,
    )
    Vote.objects.create(poll=poll, member=m_owner, item=item, quantity=1)
    Vote.objects.create(poll=poll, member=m_member, item=item, quantity=1)
    pick = pick_payer_for_poll(poll)
    assert pick is not None
    # Rotation cycles should NOT have been created/advanced
    assert g.cycles.count() == 0


@pytest.mark.django_db
def test_delete_requires_typed_confirm_for_payments_and_restore_rebuilds_rotation(poll_env):
    g = poll_env["group"]
    owner = poll_env["owner"]
    m_owner = poll_env["m_owner"]
    m_member = poll_env["m_member"]
    shop = poll_env["shop"]
    item = poll_env["item"]

    sched = PollSchedule.objects.create(group=g, name="Morning", open_time=time(9, 30), close_time=time(10, 0), default_shop=shop)
    d = date(2026, 12, 23)
    poll, _ = create_poll_for_schedule(sched, target_date=d)
    Vote.objects.create(poll=poll, member=m_owner, item=item, quantity=1)
    Vote.objects.create(poll=poll, member=m_member, item=item, quantity=1)
    poll.status = Poll.Status.CLOSED
    poll.save()
    pick_payer_for_poll(poll)
    bill = generate_bill_for_poll(poll)
    bill.payer = m_owner
    bill.save(update_fields=["payer"])
    member_line = bill.lines.get(member=m_member)
    member_line.payment.status = Payment.Status.CONFIRMED
    member_line.payment.save()

    co = APIClient()
    co.force_authenticate(user=owner)

    # Without DELETE confirmation -> 400
    r_bad = co.delete(f"/api/v1/polls/{poll.id}/", {"reason": "oops"}, format="json")
    assert r_bad.status_code == 400

    # With DELETE confirmation -> soft deletes & rebuilds rotation
    r_ok = co.delete(f"/api/v1/polls/{poll.id}/", {"reason": "oops", "confirm_text": "DELETE"}, format="json")
    assert r_ok.status_code == 200
    # Idempotent double delete
    assert co.delete(f"/api/v1/polls/{poll.id}/").status_code == 200

    # Scheduler MUST NOT recreate a deleted scheduled poll
    re_poll, created = create_poll_for_schedule(sched, target_date=d)
    assert re_poll is None and created is False

    # Deleted poll hidden from split & dues
    assert co.get(f"/api/v1/bills/{bill.id}/split/").status_code == 404

    # Restore brings it back & rebuilds rotation
    r_rest = co.post(f"/api/v1/polls/{poll.id}/restore/")
    assert r_rest.status_code == 200
    assert co.get(f"/api/v1/bills/{bill.id}/split/").status_code == 200

    # Check purge_deleted_polls only purges >30 days old
    Poll.objects.filter(pk=poll.pk).update(deleted_at=timezone.now() - timedelta(days=31))
    assert purge_deleted_polls() == 1
    assert not Poll.objects.filter(pk=poll.pk).exists()


@pytest.mark.django_db
def test_sugar_option_defaults_without_and_counts_in_summary(poll_env):
    g = poll_env["group"]
    owner = poll_env["owner"]
    member = poll_env["member"]
    shop = poll_env["shop"]
    item = poll_env["item"]  # default category is Tea

    sched = PollSchedule.objects.create(group=g, name="Tea time", default_shop=shop)
    poll, _ = create_poll_for_schedule(sched, target_date=date(2026, 12, 24))

    co, cm = APIClient(), APIClient()
    co.force_authenticate(user=owner)
    cm.force_authenticate(user=member)

    # Owner orders 2 Tea without specifying sugar -> defaults to "with"
    r1 = co.post(
        f"/api/v1/groups/{g.code}/polls/{poll.id}/vote/",
        {"items": [{"item_id": item.id, "quantity": 2}]},
        format="json",
    )
    assert r1.status_code == 200

    # Member orders 1 Tea WITHOUT sugar
    r2 = cm.post(
        f"/api/v1/groups/{g.code}/polls/{poll.id}/vote/",
        {"items": [{"item_id": item.id, "quantity": 1, "sugar_option": "without"}]},
        format="json",
    )
    assert r2.status_code == 200
    summary = r2.json()["poll_state"]["order_summary"]
    assert len(summary) == 1
    assert summary[0]["total"] == 3
    assert summary[0]["with_sugar"] == 2
    assert summary[0]["without_sugar"] == 1
