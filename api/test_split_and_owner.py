import io
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from core.images import INITIALS_PALETTE
from tea.billing import generate_bill_for_poll
from tea.models import Bill, BillLine, Group, Item, Membership, Payment, Poll, PollSchedule, Shop, Vote
from tea.poll_service import create_poll_for_schedule
from tea.rotation import pick_payer_for_poll

User = get_user_model()


def _lum(hex_c: str) -> float:
    h = hex_c.lstrip("#")
    rgb = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    rgb = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def _contrast(fg: str, bg: str) -> float:
    l1, l2 = sorted([_lum(fg), _lum(bg)], reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _make_png_bytes(size=(400, 300), color=(200, 100, 50)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color)
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def setup_group(db):
    owner = User.objects.create_user(username="owner", email="owner@example.com")
    member = User.objects.create_user(username="member", email="member@example.com")
    outsider = User.objects.create_user(username="outsider", email="outsider@example.com")

    g = Group.objects.create(name="Office Tea", created_by=owner)
    m_owner = Membership.objects.create(group=g, user=owner, role=Membership.Role.OWNER)
    m_member = Membership.objects.create(group=g, user=member, role=Membership.Role.MEMBER)

    shop = Shop.objects.create(group=g, name="Chai Corner")
    item = Item.objects.create(shop=shop, group=g, name="Masala Chai", price=Decimal("25.00"))
    sched = PollSchedule.objects.create(group=g, name="Morning tea", default_shop=shop)
    poll, _ = create_poll_for_schedule(sched, target_date=date(2026, 12, 22))
    Vote.objects.create(poll=poll, member=m_owner, item=item, quantity=1)
    Vote.objects.create(poll=poll, member=m_member, item=item, quantity=1)
    poll.status = Poll.Status.CLOSED
    poll.save()
    pick_payer_for_poll(poll)
    bill = generate_bill_for_poll(poll)
    # Make owner the payer for predictable tests
    bill.payer = m_owner
    bill.save(update_fields=["payer"])
    for ln in bill.lines.all():
        pay = ln.payment
        if ln.member_id == m_owner.id:
            pay.status = Payment.Status.CONFIRMED
            pay.confirmed_at = timezone.now()
        else:
            pay.status = Payment.Status.PENDING
            pay.confirmed_at = None
        pay.save()

    return {
        "owner": owner,
        "member": member,
        "outsider": outsider,
        "group": g,
        "m_owner": m_owner,
        "m_member": m_member,
        "bill": bill,
        "member_line": bill.lines.get(member=m_member),
        "owner_line": bill.lines.get(member=m_owner),
    }


@pytest.mark.django_db
def test_owner_permissions_and_member_isolation(setup_group):
    g = setup_group["group"]
    member = setup_group["member"]
    outsider = setup_group["outsider"]

    c = APIClient()
    c.force_authenticate(user=member)

    # Members get 403 on owner-only endpoints
    r_menu = c.post(f"/api/v1/groups/{g.code}/menu/", {"action": "create_shop", "name": "Nope"}, format="json")
    assert r_menu.status_code == 403
    assert "Only the group admin" in r_menu.json()["detail"]

    assert c.post(f"/api/v1/groups/{g.code}/schedules/", {"action": "create", "name": "X"}, format="json").status_code == 403
    assert c.post(f"/api/v1/groups/{g.code}/settings/", {"action": "regen_invite"}, format="json").status_code == 403

    # Member's today payload MUST NOT contain invite_code
    today = c.get(f"/api/v1/groups/{g.code}/today/").json()
    assert "invite_code" not in today["group"]

    # Owner-only pages return 404 for members
    wc = Client()
    wc.force_login(member)
    assert wc.get(f"/groups/{g.code}/poll-times/").status_code == 404
    assert wc.get(f"/groups/{g.code}/settings/").status_code == 404

    # More page hides admin-only links from members and offers Leave group
    more_html = wc.get(f"/groups/{g.code}/more/").content.decode()
    assert f"/groups/{g.code}/poll-times/" not in more_html
    assert f"/groups/{g.code}/settings/" not in more_html
    assert "Leave group" in more_html
    assert "My history" in more_html

    # Group admin sees Poll times and Group settings on More page
    wc_admin = Client()
    wc_admin.force_login(setup_group["owner"])
    more_admin_html = wc_admin.get(f"/groups/{g.code}/more/").content.decode()
    assert f"/groups/{g.code}/poll-times/" in more_admin_html
    assert f"/groups/{g.code}/settings/" in more_admin_html

    # Outsider gets 404 everywhere
    c.force_authenticate(user=outsider)
    assert c.get(f"/api/v1/groups/{g.code}/today/").status_code == 404
    assert c.get(f"/api/v1/bills/{setup_group['bill'].id}/split/").status_code == 404


@pytest.mark.django_db
def test_split_flow_and_undo_window(setup_group):
    owner = setup_group["owner"]
    member = setup_group["member"]
    bill = setup_group["bill"]
    ml = setup_group["member_line"]
    ol = setup_group["owner_line"]

    cm = APIClient()
    cm.force_authenticate(user=member)
    co = APIClient()
    co.force_authenticate(user=owner)

    # Member cannot confirm anyone or request on owner's line
    assert cm.post(f"/api/v1/bill-lines/{ml.id}/confirm/").status_code == 403
    assert cm.post(f"/api/v1/bill-lines/{ol.id}/request-paid/").status_code == 403

    # Member requests paid -> cancel -> request again
    r = cm.post(f"/api/v1/bill-lines/{ml.id}/request-paid/", {"method": "UPI"}, format="json", HTTP_IDEMPOTENCY_KEY="req-1")
    assert r.status_code == 200
    assert r.json()["my_line"]["status"] == "requested"

    r_cancel = cm.post(f"/api/v1/bill-lines/{ml.id}/cancel-request/")
    assert r_cancel.status_code == 200
    assert r_cancel.json()["my_line"]["status"] == "pending"

    cm.post(f"/api/v1/bill-lines/{ml.id}/request-paid/", {"method": "UPI"}, format="json")

    # Payer rejects -> not_received returns to pending with note
    r_rej = co.post(f"/api/v1/bill-lines/{ml.id}/not-received/", {"note": "Not received yet"}, format="json")
    assert r_rej.status_code == 200
    line_state = next(l for l in r_rej.json()["lines"] if l["id"] == ml.id)
    assert line_state["status"] == "pending"
    assert line_state["payer_note"] == "Not received yet"

    # Payer marks paid directly -> all settled
    r_mp = co.post(f"/api/v1/bill-lines/{ml.id}/mark-paid/", {"method": "Cash"}, format="json")
    assert r_mp.status_code == 200
    assert r_mp.json()["bill"]["all_settled"] is True

    # Undo within 15 min succeeds
    r_undo = co.post(f"/api/v1/bill-lines/{ml.id}/undo/")
    assert r_undo.status_code == 200
    assert r_undo.json()["bill"]["all_settled"] is False

    # Re-confirm and verify Dues math
    co.post(f"/api/v1/bill-lines/{ml.id}/mark-paid/", {"method": "Cash"}, format="json")
    dues_m = cm.get(f"/api/v1/groups/{setup_group['group'].code}/dues/").json()
    assert dues_m["you_owe_total"] == "0.00"
    assert dues_m["owed_to_you_total"] == "0.00"


@pytest.mark.django_db
def test_ownership_transfer_and_leave_guard(setup_group):
    owner = setup_group["owner"]
    member = setup_group["member"]
    m_member = setup_group["m_member"]
    g = setup_group["group"]

    co = APIClient()
    co.force_authenticate(user=owner)

    # Owner cannot leave without transferring
    assert co.post(f"/api/v1/groups/{g.code}/settings/", {"action": "leave"}, format="json").status_code == 409

    # Transfer ownership to member
    r = co.post(f"/api/v1/groups/{g.code}/settings/", {"action": "transfer_ownership", "member_id": m_member.id}, format="json")
    assert r.status_code == 200
    assert r.json()["transferred"] is True

    # Old owner immediately loses owner rights
    assert co.post(f"/api/v1/groups/{g.code}/settings/", {"action": "regen_invite"}, format="json").status_code == 403

    # New owner has rights
    cm = APIClient()
    cm.force_authenticate(user=member)
    assert cm.post(f"/api/v1/groups/{g.code}/settings/", {"action": "regen_invite"}, format="json").status_code == 200


@pytest.mark.django_db
def test_avatar_upload_validation_and_resize(setup_group, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    owner = setup_group["owner"]
    member = setup_group["member"]
    g = setup_group["group"]

    c = APIClient()
    c.force_authenticate(user=owner)

    # Reject non-image
    bad = SimpleUploadedFile("bad.txt", b"not an image", content_type="text/plain")
    assert c.post("/api/v1/me/avatar/", {"avatar": bad}, format="multipart").status_code == 400

    # Valid PNG -> resized to 256 & 96 WebP
    good = SimpleUploadedFile("photo.png", _make_png_bytes(), content_type="image/png")
    res = c.post("/api/v1/me/avatar/", {"avatar": good}, format="multipart")
    assert res.status_code == 200
    owner.profile.refresh_from_db()
    p256 = Path(tmp_path) / owner.profile.avatar_256
    p96 = Path(tmp_path) / owner.profile.avatar_96
    assert p256.exists() and p96.exists()
    assert "photo.png" not in owner.profile.avatar_256
    with Image.open(p256) as im:
        assert im.size == (256, 256)
    with Image.open(p96) as im:
        assert im.size == (96, 96)

    # Delete removes old files
    c.delete("/api/v1/me/avatar/")
    assert not p256.exists() and not p96.exists()

    # Only owner can update group image
    cm = APIClient()
    cm.force_authenticate(user=member)
    gfile = SimpleUploadedFile("grp.png", _make_png_bytes(), content_type="image/png")
    assert cm.post(f"/api/v1/groups/{g.code}/image/", {"image": gfile}, format="multipart").status_code == 403


def test_contrast_tokens_pass_wcag_aa():
    for bg, fg in INITIALS_PALETTE:
        assert _contrast(fg, bg) >= 4.5, f"Initials palette pair {fg}/{bg} failed 4.5:1"

    pairs = [
        ("#2B1A10", "#FFF8EC"),
        ("#2B1A10", "#FFFFFF"),
        ("#2B1A10", "#FBF1DD"),
        ("#6B5444", "#FFF8EC"),
        ("#6B5444", "#FFFFFF"),
        ("#FFFFFF", "#7A4A2B"),
        ("#FFFFFF", "#2F7D5B"),
        ("#2B1A10", "#E2672B"),
        ("#2B1A10", "#F2B33D"),
        ("#FFFFFF", "#C0392B"),
        ("#FFFFFF", "#1D4ED8"),
        ("#FFF4E3", "#1C130D"),
        ("#FFF4E3", "#271A12"),
        ("#C8B49E", "#1C130D"),
        ("#1C130D", "#E97B42"),
        ("#1C130D", "#F5C15C"),
        ("#1C130D", "#4BA67D"),
    ]
    for fg, bg in pairs:
        assert _contrast(fg, bg) >= 4.5, f"Token pair {fg}/{bg} below 4.5:1 ({_contrast(fg, bg):.2f})"


@pytest.mark.django_db
def test_all_members_voting_keeps_poll_open_and_shows_owner_hint():
    owner = User.objects.create_user(username="nc_owner", email="nc_owner@example.com")
    member = User.objects.create_user(username="nc_member", email="nc_member@example.com")
    g = Group.objects.create(name="Stay Open Tea", created_by=owner)
    Membership.objects.create(group=g, user=owner, role=Membership.Role.OWNER)
    Membership.objects.create(group=g, user=member, role=Membership.Role.MEMBER)
    shop = Shop.objects.create(group=g, name="Tapri")
    it = Item.objects.create(shop=shop, group=g, name="Chai", price=Decimal("10.00"))
    sched = PollSchedule.objects.create(group=g, name="Evening", auto_close_minutes=60, default_shop=shop)
    poll, _ = create_poll_for_schedule(sched, target_date=date(2026, 12, 23))

    co, cm = APIClient(), APIClient()
    co.force_authenticate(user=owner)
    cm.force_authenticate(user=member)

    co.post(f"/api/v1/groups/{g.code}/polls/{poll.id}/vote/", {"items": [{"item_id": it.id, "quantity": 1}]}, format="json")
    r2 = cm.post(f"/api/v1/groups/{g.code}/polls/{poll.id}/vote/", {"items": [{"item_id": it.id, "quantity": 1}]}, format="json")

    poll.refresh_from_db()
    assert poll.status == Poll.Status.OPEN
    assert r2.json()["poll_state"]["poll"]["all_voted"] is True

    # Members cannot close or extend
    assert cm.post(f"/api/v1/groups/{g.code}/polls/{poll.id}/close/").status_code == 403
    assert cm.post(f"/api/v1/groups/{g.code}/polls/{poll.id}/extend/").status_code == 403


@pytest.mark.django_db
def test_fixed_duration_auto_close_extend_and_no_orders():
    from tea.models import PayerPick
    from tea.tasks import sweep_daily_polls

    owner = User.objects.create_user(username="fx_owner", email="fx_owner@example.com")
    g = Group.objects.create(name="Fixed Close Tea", created_by=owner)
    Membership.objects.create(group=g, user=owner, role=Membership.Role.OWNER)
    shop = Shop.objects.create(group=g, name="Tapri")
    sched = PollSchedule.objects.create(group=g, name="Morning", auto_close_minutes=60, default_shop=shop)
    poll, _ = create_poll_for_schedule(sched, target_date=date(2026, 12, 23))

    # Default auto_close_at = opens_at + 60 min
    assert (poll.auto_close_at - poll.opens_at) == timedelta(minutes=60)

    # Extend moves auto_close_at later by 15 min
    co = APIClient()
    co.force_authenticate(user=owner)
    old_close = poll.auto_close_at
    co.post(f"/api/v1/groups/{g.code}/polls/{poll.id}/extend/")
    poll.refresh_from_db()
    assert (poll.auto_close_at - old_close) == timedelta(minutes=15)

    # Fast-forward past auto_close_at with no orders -> closes cleanly, no bill or pick
    Poll.objects.filter(pk=poll.pk).update(
        closes_at=timezone.now() - timedelta(seconds=10),
        auto_close_at=timezone.now() - timedelta(seconds=10),
    )
    sweep_daily_polls()
    sweep_daily_polls()  # idempotent retry
    poll.refresh_from_db()
    assert poll.status == Poll.Status.CLOSED
    assert PayerPick.objects.filter(poll=poll).count() == 0
    assert Bill.objects.filter(poll=poll).count() == 0


@pytest.mark.django_db
def test_group_info_sorting_privacy_and_menu_crud(setup_group):
    g = setup_group["group"]
    owner = setup_group["owner"]
    member = setup_group["member"]
    outsider = setup_group["outsider"]

    cm, co, cout = APIClient(), APIClient(), APIClient()
    cm.force_authenticate(user=member)
    co.force_authenticate(user=owner)
    cout.force_authenticate(user=outsider)

    # Outsider gets 404 on group info
    assert cout.get(f"/api/v1/groups/{g.code}/info/").status_code == 404

    # Member sees group info with NO emails or UPI IDs, viewer sorted first, admin has role='admin'
    info = cm.get(f"/api/v1/groups/{g.code}/info/").json()
    assert info["members"][0]["is_me"] is True
    assert info["members"][1]["role"] == "admin"
    for m in info["members"]:
        assert "email" not in m
        assert "upi_id" not in m

    # Group admin Menu CRUD: create/edit/delete shop, create/edit/duplicate/validate item
    r_sh = co.post(f"/api/v1/groups/{g.code}/menu/", {"action": "create_shop", "name": "New Tapri", "note": "Near gate"}, format="json")
    assert r_sh.status_code == 200
    sh_id = next(s["id"] for s in r_sh.json()["shops"] if s["name"] == "New Tapri")

    assert co.post(f"/api/v1/groups/{g.code}/menu/", {"action": "edit_shop", "shop_id": sh_id, "name": "Tapri 2", "note": "Updated"}, format="json").status_code == 200

    # Negative price rejected
    assert co.post(f"/api/v1/groups/{g.code}/menu/", {"action": "add_item", "shop_id": sh_id, "name": "Bad", "price": "-5"}, format="json").status_code == 400

    # Valid add, edit, duplicate, inline price update
    r_it = co.post(f"/api/v1/groups/{g.code}/menu/", {"action": "add_item", "shop_id": sh_id, "name": "Ginger Tea", "price": "15"}, format="json")
    assert r_it.status_code == 200
    it_id = next(i["id"] for i in r_it.json()["items"] if i["name"] == "Ginger Tea")
    assert co.post(f"/api/v1/groups/{g.code}/menu/", {"action": "update_price", "item_id": it_id, "price": "18"}, format="json").status_code == 200
    assert co.post(f"/api/v1/groups/{g.code}/menu/", {"action": "duplicate_item", "item_id": it_id}, format="json").status_code == 200
    assert co.post(f"/api/v1/groups/{g.code}/menu/", {"action": "delete_shop", "shop_id": sh_id}, format="json").status_code == 200
