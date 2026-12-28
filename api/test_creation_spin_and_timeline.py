from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from tea.billing import generate_bill_for_poll
from tea.models import (
    CycleMember,
    Group,
    Item,
    Membership,
    PayerPick,
    Payment,
    Poll,
    PollSchedule,
    Shop,
    Vote,
)
from tea.poll_service import create_poll_for_schedule
from tea.rotation import get_or_create_active_cycle

User = get_user_model()


@pytest.fixture
def spin_group():
    u1 = User.objects.create_user(username="sp_admin", email="sp_admin@example.com")
    u2 = User.objects.create_user(username="sp_m2", email="sp_m2@example.com")
    u3 = User.objects.create_user(username="sp_m3", email="sp_m3@example.com")
    g = Group.objects.create(name="Spin Group", created_by=u1)
    m1 = Membership.objects.create(group=g, user=u1, role=Membership.Role.ADMIN)
    m2 = Membership.objects.create(group=g, user=u2, role=Membership.Role.MEMBER)
    m3 = Membership.objects.create(group=g, user=u3, role=Membership.Role.MEMBER)
    shop = Shop.objects.create(group=g, name="Tea Stall", active=True)
    item = Item.objects.create(shop=shop, group=g, name="Chai", price=Decimal("10.00"), active=True)
    get_or_create_active_cycle(g)
    return {"group": g, "admin": m1, "m2": m2, "m3": m3, "shop": shop, "item": item}


@pytest.mark.django_db
def test_start_poll_picks_payer_immediately_and_blocks_skip(spin_group):
    g = spin_group["group"]
    admin = spin_group["admin"]
    c_admin = APIClient()
    c_admin.force_authenticate(user=admin.user)

    res = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Evening spin", "duration": "60", "notify": False},
        format="json",
    )
    assert res.status_code == 201
    data = res.json()
    poll_id = data["poll_id"]
    pick = data["payer_pick"]
    assert pick is not None
    assert pick["spinner"]["candidates"]
    assert len(pick["spinner"]["candidates"]) == 3

    # The chosen payer cannot mark "Not today"
    payer_m = Membership.objects.get(id=pick["member_id"])
    c_payer = APIClient()
    c_payer.force_authenticate(user=payer_m.user)
    skip_res = c_payer.post(
        f"/api/v1/groups/{g.code}/polls/{poll_id}/vote/",
        {"choice": "skip"},
        format="json",
    )
    assert skip_res.status_code == 400
    assert skip_res.json()["code"] == "payer_cannot_skip"

    # Another member CAN still mark "Not today"
    other_m = next(m for m in [admin, spin_group["m2"], spin_group["m3"]] if m.id != payer_m.id)
    c_other = APIClient()
    c_other.force_authenticate(user=other_m.user)
    ok_skip = c_other.post(
        f"/api/v1/groups/{g.code}/polls/{poll_id}/vote/",
        {"choice": "skip"},
        format="json",
    )
    assert ok_skip.status_code == 200


@pytest.mark.django_db
def test_admin_paid_offline_and_respin_while_poll_open(spin_group):
    g = spin_group["group"]
    admin = spin_group["admin"]
    c_admin = APIClient()
    c_admin.force_authenticate(user=admin.user)

    res = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Morning spin", "duration": "60", "notify": False},
        format="json",
    )
    assert res.status_code == 201
    poll_id = res.json()["poll_id"]
    old_payer_id = res.json()["payer_pick"]["member_id"]

    # Admin marks old payer paid offline & re-spins while poll is still OPEN
    rp = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/{poll_id}/repick/",
        {"mode": "paid_offline", "reason": "Already paid yesterday"},
        format="json",
    )
    assert rp.status_code == 200
    new_pick = rp.json()["poll_state"]["payer_pick"]
    assert new_pick is not None
    assert new_pick["member_id"] != old_payer_id

    # Old payer is marked paid_offline in the active cycle
    assert CycleMember.objects.filter(
        cycle__group=g, cycle__closed_at__isnull=True, member_id=old_payer_id, paid_offline=True
    ).exists()

    # Old payer is NOT on the new spinner wheel
    spinner_ids = {c["id"] for c in new_pick["spinner"]["candidates"]}
    assert old_payer_id not in spinner_ids


@pytest.mark.django_db
def test_timeline_pagination_and_pending_dues(spin_group):
    g = spin_group["group"]
    admin, m2 = spin_group["admin"], spin_group["m2"]
    item = spin_group["item"]
    now = timezone.now()

    created_polls = []
    for i in range(5):
        p = Poll.objects.create(
            group=g,
            title=f"Poll #{i + 1}",
            date=timezone.localdate() - timedelta(days=5 - i),
            status=Poll.Status.CLOSED,
            opens_at=now - timedelta(days=5 - i),
            closes_at=now - timedelta(days=5 - i) + timedelta(minutes=30),
        )
        created_polls.append(p)

    # Make admin payer on Poll #4 and #5, m2 owes Rs.10 on each
    for p in created_polls[3:]:
        PayerPick.objects.create(poll=p, member=admin, kind=PayerPick.Kind.REGULAR)
        Vote.objects.create(poll=p, member=m2, item=item, quantity=1, is_skip=False)
        Vote.objects.create(poll=p, member=admin, item=item, quantity=1, is_skip=False)
        generate_bill_for_poll(p)

    cm2 = APIClient()
    cm2.force_authenticate(user=m2.user)

    # Page 1 (latest 2 polls)
    r1 = cm2.get(f"/api/v1/groups/{g.code}/timeline/?limit=2")
    assert r1.status_code == 200
    d1 = r1.json()
    assert len(d1["polls"]) == 2
    assert d1["has_more"] is True
    assert d1["polls"][0]["id"] == created_polls[3].id
    assert d1["polls"][1]["id"] == created_polls[4].id
    assert d1["pending_dues"]["unpaid_poll_count"] == 2
    assert Decimal(d1["pending_dues"]["total_i_owe"]) == Decimal("20.00")

    # Page 2 (scroll up using before_id)
    r2 = cm2.get(f"/api/v1/groups/{g.code}/timeline/?before_id={d1['next_before_id']}&limit=2")
    assert r2.status_code == 200
    d2 = r2.json()
    assert len(d2["polls"]) == 2
    assert d2["has_more"] is True
    assert d2["polls"][0]["id"] == created_polls[1].id
    assert d2["polls"][1]["id"] == created_polls[2].id

    # Dedicated my-dues endpoint returns both unpaid polls
    r_dues = cm2.get(f"/api/v1/groups/{g.code}/my-dues/")
    assert r_dues.status_code == 200
    assert r_dues.json()["unpaid_poll_count"] == 2

    # Home API shows pending dues and group image fields
    r_home = cm2.get("/api/v1/home/")
    assert r_home.status_code == 200
    g_row = next(x for x in r_home.json()["groups"] if x["code"] == g.code)
    assert g_row["pending_dues_count"] == 2
    assert Decimal(g_row["pending_dues_amount"]) == Decimal("20.00")
    assert "image_url" in g_row
    assert g_row["latest_poll"]["id"] == created_polls[4].id


@pytest.mark.django_db
def test_scheduled_poll_picks_payer_on_creation(spin_group):
    g = spin_group["group"]
    shop = spin_group["shop"]
    sched = PollSchedule.objects.create(group=g, name="Afternoon Tea", default_shop=shop, weekdays="0,1,2,3,4,5,6")
    poll, created = create_poll_for_schedule(sched, target_date=date(2026, 12, 28))
    assert created is True
    assert poll is not None
    assert PayerPick.objects.filter(poll=poll).exists()


@pytest.mark.django_db
def test_anyone_can_add_poll_specific_item_and_others_can_vote_and_bill(spin_group):
    g = spin_group["group"]
    m2, m3 = spin_group["m2"], spin_group["m3"]
    c_m2, c_m3 = APIClient(), APIClient()
    c_m2.force_authenticate(user=m2.user)
    c_m3.force_authenticate(user=m3.user)

    poll = Poll.objects.create(
        group=g,
        title="Snack poll",
        date=timezone.localdate(),
        status=Poll.Status.OPEN,
        opens_at=timezone.now(),
        closes_at=timezone.now() + timedelta(minutes=30),
    )
    PayerPick.objects.create(poll=poll, member=m2, kind=PayerPick.Kind.REGULAR)

    # Regular member m3 adds a poll-specific item with rate Rs.22.50
    add_res = c_m3.post(
        f"/api/v1/groups/{g.code}/polls/{poll.id}/items/",
        {"name": "Egg Puff", "price": "22.50", "category": "snacks"},
        format="json",
    )
    assert add_res.status_code == 201
    new_item_id = add_res.json()["item"]["id"]
    assert add_res.json()["item"]["is_poll_specific"] is True

    # Must NOT leak into the main group menu (Item.objects.visible_to)
    assert not Item.objects.visible_to(g).filter(id=new_item_id).exists()

    # Another member (m2) CAN see it in this poll and vote for it
    vote_res = c_m2.post(
        f"/api/v1/groups/{g.code}/polls/{poll.id}/vote/",
        {"items": [{"item_id": new_item_id, "quantity": 2}]},
        format="json",
    )
    assert vote_res.status_code == 200
    assert any(it["id"] == new_item_id and it["is_poll_specific"] for it in vote_res.json()["poll_state"]["items"])

    # m3 votes for 1 Egg Puff too
    c_m3.post(
        f"/api/v1/groups/{g.code}/polls/{poll.id}/vote/",
        {"items": [{"item_id": new_item_id, "quantity": 1}]},
        format="json",
    )

    # Non-admin, non-payer member (m3) CANNOT close the poll
    forbid_close = c_m3.post(f"/api/v1/groups/{g.code}/polls/{poll.id}/close/", format="json")
    assert forbid_close.status_code == 403

    # Non-admin PAYER (m2) CAN close the poll and bill includes exact rate!
    ok_close = c_m2.post(f"/api/v1/groups/{g.code}/polls/{poll.id}/close/", format="json")
    assert ok_close.status_code == 200
    poll.refresh_from_db()
    assert poll.status == Poll.Status.CLOSED
    from tea.models import Bill
    bill = Bill.objects.get(poll=poll)
    assert bill.total_amount == Decimal("67.50")  # (2 + 1) * 22.50


@pytest.mark.django_db
def test_already_paid_member_excluded_even_when_counts_toward_rotation_false(spin_group):
    g = spin_group["group"]
    admin = spin_group["admin"]
    c_admin = APIClient()
    c_admin.force_authenticate(user=admin.user)

    # First poll counts toward rotation -> picks payer P1 and marks them paid in current loop
    r1 = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Evening Tea", "duration": "60", "notify": False, "counts_toward_rotation": True},
        format="json",
    )
    assert r1.status_code == 201
    p1_id = r1.json()["payer_pick"]["member_id"]

    # Second manual poll with counts_toward_rotation=False must STILL exclude P1 from the wheel
    r2 = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Tea now", "duration": "60", "notify": False, "counts_toward_rotation": False},
        format="json",
    )
    assert r2.status_code == 201
    p2_pick = r2.json()["payer_pick"]
    cand_ids = {c["id"] for c in p2_pick["spinner"]["candidates"]}
    assert p1_id not in cand_ids
    assert p2_pick["member_id"] != p1_id


@pytest.mark.django_db
def test_deleting_open_or_closed_poll_restores_payer_to_loop(spin_group):
    g = spin_group["group"]
    admin = spin_group["admin"]
    c_admin = APIClient()
    c_admin.force_authenticate(user=admin.user)

    # 1) Create an OPEN poll (payer is picked immediately and marked paid in current cycle)
    r = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Mistake poll", "duration": "60", "notify": False, "counts_toward_rotation": True},
        format="json",
    )
    assert r.status_code == 201
    poll_id = r.json()["poll_id"]
    payer_id = r.json()["payer_pick"]["member_id"]
    assert CycleMember.objects.filter(
        cycle__group=g, cycle__closed_at__isnull=True, member_id=payer_id, paid_poll_id=poll_id
    ).exists()

    # Delete the OPEN poll -> payer must be restored back into the loop (paid_poll=None)
    del_res = c_admin.delete(f"/api/v1/polls/{poll_id}/", format="json")
    assert del_res.status_code == 200
    assert not CycleMember.objects.filter(
        cycle__group=g, cycle__closed_at__isnull=True, member_id=payer_id, paid_poll__isnull=False
    ).exists()

    # 2) Create a poll, vote, CLOSE it, then delete it -> payer must be restored back into the loop
    r2 = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Closed then deleted", "duration": "60", "notify": False, "counts_toward_rotation": True},
        format="json",
    )
    poll2_id = r2.json()["poll_id"]
    payer2_id = r2.json()["payer_pick"]["member_id"]
    c_admin.post(
        f"/api/v1/groups/{g.code}/polls/{poll2_id}/vote/",
        {"items": [{"item_id": spin_group["item"].id, "quantity": 1}]},
        format="json",
    )
    c_admin.post(f"/api/v1/groups/{g.code}/polls/{poll2_id}/close/", format="json")
    assert CycleMember.objects.filter(
        cycle__group=g, cycle__closed_at__isnull=True, member_id=payer2_id, paid_poll_id=poll2_id
    ).exists()

    del2 = c_admin.delete(f"/api/v1/polls/{poll2_id}/", format="json")
    assert del2.status_code == 200
    assert not CycleMember.objects.filter(
        cycle__group=g, cycle__closed_at__isnull=True, member_id=payer2_id, paid_poll__isnull=False
    ).exists()



