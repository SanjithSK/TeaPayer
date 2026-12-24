from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.services import get_or_create_profile
from tea.billing import generate_bill_for_poll
from tea.models import Bill, CycleMember, Group, Item, Membership, PayerPick, Payment, Poll, Shop, Vote, VoteItem
from tea.poll_service import build_poll_state
from tea.rotation import get_or_create_active_cycle, mark_member_paid_offline, pick_payer_for_poll, rebuild_rotation, repick_payer, reset_rotation

User = get_user_model()


def _mk_user(name: str):
    u = User.objects.create_user(username=name.lower(), email=f"{name.lower()}@example.com")
    p = get_or_create_profile(u)
    p.display_name = name
    p.onboarded = True
    p.save()
    return u


@pytest.fixture
def trio_env(db):
    ramesh_u = _mk_user("Ramesh")
    suresh_u = _mk_user("Suresh")
    gopesh_u = _mk_user("Gopesh")
    g = Group.objects.create(name="Chai Trio", created_by=ramesh_u)
    m_ramesh = Membership.objects.create(group=g, user=ramesh_u, role=Membership.Role.ADMIN)
    m_suresh = Membership.objects.create(group=g, user=suresh_u, role=Membership.Role.MEMBER)
    m_gopesh = Membership.objects.create(group=g, user=gopesh_u, role=Membership.Role.MEMBER)
    shop = Shop.objects.create(group=g, name="Sharma Tea")
    tea = Item.objects.create(shop=shop, group=g, name="Tea", category=Item.Category.TEA, price=Decimal("10.00"))
    samosa = Item.objects.create(shop=shop, group=g, name="Samosa", category=Item.Category.SNACKS, price=Decimal("15.00"))
    return {
        "group": g,
        "ramesh": m_ramesh,
        "suresh": m_suresh,
        "gopesh": m_gopesh,
        "shop": shop,
        "tea": tea,
        "samosa": samosa,
    }


@pytest.mark.django_db
def test_reset_roll_clears_rotation_and_survives_rebuild(trio_env):
    g = trio_env["group"]
    ramesh, suresh, gopesh = trio_env["ramesh"], trio_env["suresh"], trio_env["gopesh"]
    tea = trio_env["tea"]

    today = timezone.localdate()
    poll = Poll.objects.create(
        group=g,
        date=today,
        status=Poll.Status.CLOSED,
        opens_at=timezone.now(),
        closes_at=timezone.now() + timedelta(minutes=30),
    )
    for m in (ramesh, suresh, gopesh):
        Vote.objects.create(poll=poll, member=m, item=tea, quantity=1)
    pick_payer_for_poll(poll, manual_member=ramesh)
    bill = generate_bill_for_poll(poll)

    # Ramesh is marked paid in Round #1
    c_old = get_or_create_active_cycle(g)
    assert c_old.cycle_members.get(member=ramesh).paid_poll_id == poll.id

    # Non-admin cannot reset roll
    c_member = APIClient()
    c_member.force_authenticate(user=suresh.user)
    assert c_member.post(f"/api/v1/groups/{g.code}/settings/", {"action": "reset_rotation"}, format="json").status_code == 403

    # Admin resets roll via settings API
    c_admin = APIClient()
    c_admin.force_authenticate(user=ramesh.user)
    r = c_admin.post(f"/api/v1/groups/{g.code}/settings/", {"action": "reset_rotation"}, format="json")
    assert r.status_code == 200
    assert r.json()["rotation_reset_at"] is not None

    # Past bill stays untouched
    assert Bill.objects.filter(pk=bill.pk).exists()

    # Fresh Round #1 with everyone waiting
    c_new = get_or_create_active_cycle(g)
    assert c_new.number == 1
    assert not c_new.cycle_members.filter(paid_poll__isnull=False).exists()
    assert not c_new.cycle_members.filter(paid_offline=True).exists()
    ramesh.refresh_from_db()
    assert ramesh.last_paid_at is None

    # Rebuilding rotation does NOT bring back pre-reset test poll
    rebuild_rotation(g)
    c_after = get_or_create_active_cycle(g)
    assert not c_after.cycle_members.filter(paid_poll__isnull=False).exists()


@pytest.mark.django_db
def test_mark_paid_offline_and_repick_keeps_order_in_split(trio_env):
    g = trio_env["group"]
    ramesh, suresh, gopesh = trio_env["ramesh"], trio_env["suresh"], trio_env["gopesh"]
    tea = trio_env["tea"]

    today = timezone.localdate()
    yesterday = today - timedelta(days=1)

    poll = Poll.objects.create(
        group=g,
        date=today,
        status=Poll.Status.CLOSED,
        opens_at=timezone.now(),
        closes_at=timezone.now() + timedelta(minutes=30),
    )
    for m in (ramesh, suresh, gopesh):
        Vote.objects.create(poll=poll, member=m, item=tea, quantity=1)
    pick_payer_for_poll(poll, manual_member=ramesh)
    generate_bill_for_poll(poll)

    # Admin marks Ramesh paid offline yesterday and re-picks
    c_admin = APIClient()
    c_admin.force_authenticate(user=ramesh.user)
    resp = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/{poll.id}/repick/",
        {"mode": "paid_offline", "offline_date": yesterday.isoformat(), "reason": "Paid yesterday offline"},
        format="json",
    )
    assert resp.status_code == 200

    new_pick = PayerPick.objects.get(poll=poll)
    assert new_pick.member_id in (suresh.id, gopesh.id)

    # Ramesh's vote is NOT skipped and stays in the bill split (total 3 * 10 = 30)
    assert not Vote.objects.get(poll=poll, member=ramesh).is_skip
    new_bill = Bill.objects.get(poll=poll)
    assert new_bill.total_amount == Decimal("30.00")
    assert new_bill.lines.count() == 3

    # Ramesh is marked paid_offline in current cycle and won't be picked again
    cm_r = get_or_create_active_cycle(g).cycle_members.get(member=ramesh)
    assert cm_r.paid_offline is True
    assert cm_r.paid_offline_date == yesterday
    assert cm_r.paid_poll_id is None

    # Preserved across rebuild_rotation
    rebuild_rotation(g)
    cm_r_after = get_or_create_active_cycle(g).cycle_members.get(member=ramesh)
    assert cm_r_after.paid_offline is True
    assert cm_r_after.paid_offline_date == yesterday

    # Next day's pick must choose the remaining unpaid member (not Ramesh or today's payer)
    tomorrow = today + timedelta(days=1)
    poll2 = Poll.objects.create(
        group=g,
        date=tomorrow,
        status=Poll.Status.CLOSED,
        opens_at=timezone.now(),
        closes_at=timezone.now() + timedelta(minutes=30),
    )
    for m in (ramesh, suresh, gopesh):
        Vote.objects.create(poll=poll2, member=m, item=tea, quantity=1)
    pick2 = pick_payer_for_poll(poll2)
    expected_third = suresh.id if new_pick.member_id == gopesh.id else gopesh.id
    assert pick2.member_id == expected_third


@pytest.mark.django_db
def test_paid_offline_via_turns_api_and_undo(trio_env):
    g = trio_env["group"]
    ramesh, suresh = trio_env["ramesh"], trio_env["suresh"]
    c_admin = APIClient()
    c_admin.force_authenticate(user=ramesh.user)

    yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
    r = c_admin.post(
        f"/api/v1/groups/{g.code}/fairness/",
        {"action": "mark_paid_offline", "member_id": suresh.id, "offline_date": yesterday, "note": "Cash at stall"},
        format="json",
    )
    assert r.status_code == 200
    entry = next(e for e in r.json()["entries"] if e["member_id"] == suresh.id)
    assert entry["paid"] is True
    assert entry["paid_offline"] is True
    assert entry["paid_offline_date"] == yesterday

    # Undo offline mark
    r2 = c_admin.post(
        f"/api/v1/groups/{g.code}/fairness/",
        {"action": "unmark_paid_offline", "member_id": suresh.id},
        format="json",
    )
    assert r2.status_code == 200
    entry2 = next(e for e in r2.json()["entries"] if e["member_id"] == suresh.id)
    assert entry2["paid"] is False
    assert entry2["paid_offline"] is False


@pytest.mark.django_db
def test_order_summary_with_sugar_preferences_leaves_split_unchanged(trio_env):
    g = trio_env["group"]
    ramesh, suresh, gopesh = trio_env["ramesh"], trio_env["suresh"], trio_env["gopesh"]
    tea, samosa = trio_env["tea"], trio_env["samosa"]

    poll = Poll.objects.create(
        group=g,
        date=timezone.localdate(),
        status=Poll.Status.OPEN,
        opens_at=timezone.now(),
        closes_at=timezone.now() + timedelta(minutes=30),
    )

    for member, payload in [
        (ramesh, [{"item_id": tea.id, "quantity": 1, "without_sugar_qty": 0}]),
        (suresh, [{"item_id": tea.id, "quantity": 1, "without_sugar_qty": 0}, {"item_id": samosa.id, "quantity": 1, "without_sugar_qty": 1}]),
        (gopesh, [{"item_id": tea.id, "quantity": 1, "without_sugar_qty": 1}]),
    ]:
        cl = APIClient()
        cl.force_authenticate(user=member.user)
        res = cl.post(f"/api/v1/groups/{g.code}/polls/{poll.id}/vote/", {"items": payload}, format="json")
        assert res.status_code == 200

    state = build_poll_state(poll)
    summary = state["order_summary"]
    assert summary["total_people"] == 3
    assert summary["total_items"] == 4

    tea_row = next(it for it in summary["items"] if it["item_id"] == tea.id)
    assert tea_row["total_qty"] == 3
    assert tea_row["with_sugar_qty"] == 2
    assert tea_row["without_sugar_qty"] == 1
    assert tea_row["summary_text"] == "Tea 3 (2 with sugar, 1 without sugar)"

    samosa_row = next(it for it in summary["items"] if it["item_id"] == samosa.id)
    assert samosa_row["total_qty"] == 1
    assert samosa_row["has_sugar_option"] is False
    assert samosa_row["summary_text"] == "Samosa 1"
    assert "Tea 3 (2 with sugar, 1 without sugar)" in summary["copy_text"]

    # Split billing is completely unchanged
    poll.status = Poll.Status.CLOSED
    poll.save()
    pick_payer_for_poll(poll, manual_member=ramesh)
    bill = generate_bill_for_poll(poll)
    assert bill.total_amount == Decimal("45.00")
    assert bill.lines.get(member=gopesh).item_name_snapshot == "Tea"
    assert bill.lines.get(member=gopesh).amount == Decimal("10")


@pytest.mark.django_db
def test_manual_poll_single_and_multiselect_shops(trio_env):
    g = trio_env["group"]
    ramesh = trio_env["ramesh"]
    shop_a = trio_env["shop"]
    tea_a = trio_env["tea"]
    samosa_a = trio_env["samosa"]

    shop_b = Shop.objects.create(group=g, name="Gupta Coffee")
    coffee_b = Item.objects.create(shop=shop_b, group=g, name="Filter Coffee", category=Item.Category.COFFEE, price=Decimal("20.00"))
    shop_c = Shop.objects.create(group=g, name="Unselected Bakery")
    bun_c = Item.objects.create(shop=shop_c, group=g, name="Cream Bun", category=Item.Category.SNACKS, price=Decimal("18.00"))

    c_admin = APIClient()
    c_admin.force_authenticate(user=ramesh.user)

    # Empty shops list rejected when visible shops exist
    r_empty = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Empty", "shops": []},
        format="json",
    )
    assert r_empty.status_code == 400

    # Single shop: only Shop B's items listed, shop_name = Gupta Coffee
    r_single = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Coffee Break", "shops": [shop_b.id], "notify": False},
        format="json",
    )
    assert r_single.status_code == 201
    st_single = r_single.json()["poll_state"]
    assert st_single["poll"]["shop_name"] == "Gupta Coffee"
    assert [it["id"] for it in st_single["items"]] == [coffee_b.id]

    # Multi-select shops (Shop A + Shop B): Shop C excluded
    r_multi = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Combo Poll", "shops": [shop_a.id, shop_b.id], "notify": False},
        format="json",
    )
    assert r_multi.status_code == 201
    st_multi = r_multi.json()["poll_state"]
    assert st_multi["poll"]["shop_name"] == "Gupta Coffee, Sharma Tea"
    multi_item_ids = {it["id"] for it in st_multi["items"]}
    assert multi_item_ids == {tea_a.id, samosa_a.id, coffee_b.id}
    assert bun_c.id not in multi_item_ids

    # Narrowing items inside selected shops ignores unselected shop's item
    r_items = c_admin.post(
        f"/api/v1/groups/{g.code}/polls/start-now/",
        {"name": "Tea Only", "shops": [shop_a.id, shop_b.id], "items": [tea_a.id, bun_c.id], "notify": False},
        format="json",
    )
    assert r_items.status_code == 201
    assert [it["id"] for it in r_items.json()["poll_state"]["items"]] == [tea_a.id]

    # available_shops payload on today endpoint includes items and counts
    today_res = c_admin.get(f"/api/v1/groups/{g.code}/today/")
    assert today_res.status_code == 200
    avail = {s["id"]: s for s in today_res.json()["available_shops"]}
    assert avail[shop_a.id]["item_count"] == 2
    assert avail[shop_b.id]["item_count"] == 1
    assert avail[shop_b.id]["items"][0]["name"] == "Filter Coffee"


@pytest.mark.django_db
def test_upi_qr_generation_and_non_payer_today_view(trio_env):
    from tea.poll_service import close_poll_and_finalize, make_upi_link_and_qr

    upi_url, qr_svg = make_upi_link_and_qr("ramesh@upi", "Ramesh", Decimal("25.00"), "ChaiRound test")
    assert upi_url.startswith("upi://pay?pa=ramesh%40upi")
    assert "<svg" in qr_svg

    g = trio_env["group"]
    ramesh = trio_env["ramesh"]
    suresh = trio_env["suresh"]
    tea = trio_env["tea"]

    for m in (ramesh, suresh):
        m.user.profile.upi_id = f"{m.user.username}@upi"
        m.user.profile.save(update_fields=["upi_id"])

    poll = Poll.objects.create(
        group=g,
        schedule=trio_env["schedule"],
        shop=trio_env["shop"],
        date=timezone.localdate(),
        status=Poll.Status.OPEN,
        opens_at=timezone.now(),
        closes_at=timezone.now() + timedelta(minutes=30),
    )
    Vote.objects.create(poll=poll, member=ramesh, item=tea, quantity=1)
    Vote.objects.create(poll=poll, member=suresh, item=tea, quantity=2)
    pick, bill = close_poll_and_finalize(poll)
    assert pick is not None and bill is not None

    non_payer = suresh if pick.member_id == ramesh.id else ramesh
    client = APIClient()
    client.force_authenticate(user=non_payer.user)

    res = client.get(f"/api/v1/groups/{g.code}/today/?poll={poll.id}")
    assert res.status_code == 200
    assert res.json()["bill"]["upi_url"].startswith("upi://pay?")
    assert "<svg" in res.json()["bill"]["upi_qr_svg"]

    split_res = client.get(f"/api/v1/bills/{bill.id}/split/")
    assert split_res.status_code == 200
    assert "<svg" in split_res.json()["upi_qr_svg"]

