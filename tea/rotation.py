import secrets
from datetime import datetime, time, timedelta
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from .models import (
    AuditLog,
    Bill,
    CycleMember,
    Group,
    Membership,
    PayerPick,
    Poll,
    RotationCycle,
    Vote,
)


def get_or_create_active_cycle(group: Group, schedule=None) -> RotationCycle:
    if group.rotation_scope == Group.RotationScope.SEPARATE and schedule is not None:
        cycle = group.cycles.filter(schedule=schedule, closed_at__isnull=True).order_by("-number").first()
        if not cycle:
            last_num = group.cycles.filter(schedule=schedule).order_by("-number").values_list("number", flat=True).first() or 0
            cycle = RotationCycle.objects.create(group=group, schedule=schedule, number=last_num + 1)
    else:
        cycle = group.cycles.filter(schedule__isnull=True, closed_at__isnull=True).order_by("-number").first()
        if not cycle:
            last_num = group.cycles.filter(schedule__isnull=True).order_by("-number").values_list("number", flat=True).first() or 0
            cycle = RotationCycle.objects.create(group=group, schedule=None, number=last_num + 1)

    active_members = group.memberships.filter(active=True)
    existing_ids = set(cycle.cycle_members.values_list("member_id", flat=True))
    missing = [
        CycleMember(cycle=cycle, member=m)
        for m in active_members
        if m.id not in existing_ids
    ]
    if missing:
        CycleMember.objects.bulk_create(missing, ignore_conflicts=True)
    return cycle


def _build_spinner_data(candidates: list[Membership], chosen: Membership) -> dict:
    idx = next((i for i, m in enumerate(candidates) if m.id == chosen.id), 0)
    cand_payload = []
    for m in candidates:
        prof = getattr(m.user, "profile", None)
        av = prof.get_avatar_payload() if prof else {}
        cand_payload.append({
            "id": m.id,
            "name": m.display_name,
            "avatar_url": av.get("avatar_url") or "",
        })
    return {
        "candidates": cand_payload,
        "winner_index": idx,
        "winner_id": chosen.id,
        "winner_name": chosen.display_name,
        "extra_rotations": 5 + secrets.randbelow(3),
        "slice_offset": (20 + secrets.randbelow(60)) / 100.0,
        "duration_ms": 4200,
    }


def _maybe_close_cycle(cycle: RotationCycle) -> None:
    """
    Close the loop when every active member who attended at least once has paid in it.
    Any active member who joined on or before cycle.started_at and did NOT attend
    (and is not excused) gets catchup_turns += 1.
    """
    if not cycle.cycle_members.filter(
        Q(paid_poll__isnull=False) | Q(paid_offline=True),
        member__active=True,
    ).exists():
        return
    if cycle.cycle_members.filter(
        member__active=True,
        attended=True,
        paid_poll__isnull=True,
        paid_offline=False,
    ).exists():
        return

    now = timezone.now()
    cycle.closed_at = now
    cycle.save(update_fields=["closed_at"])

    entries_by_member = {cm.member_id: cm for cm in cycle.cycle_members.select_related("member")}
    for m in cycle.group.memberships.filter(active=True):
        if m.joined_at > cycle.started_at:
            continue
        cm = entries_by_member.get(m.id)
        if cm and (cm.attended or cm.excused or cm.paid_poll_id is not None or cm.paid_offline):
            continue
        m.catchup_turns += 1
        if m.catchup_since is None:
            m.catchup_since = now
        m.save(update_fields=["catchup_turns", "catchup_since"])

    # Open the next loop with everyone pending
    next_cycle = RotationCycle.objects.create(
        group=cycle.group, schedule=cycle.schedule, number=cycle.number + 1
    )
    CycleMember.objects.bulk_create(
        [CycleMember(cycle=next_cycle, member=m) for m in cycle.group.memberships.filter(active=True)]
    )


def pick_payer_for_poll(
    poll: Poll,
    manual_member: Membership | None = None,
    actor=None,
    reason: str = "",
    exclude_member_ids: set[int] | None = None,
) -> PayerPick | None:
    """
    Select today's payer for `poll` using the fair rotation priority rules.
    Idempotent: returns existing PayerPick if already created.
    """
    with transaction.atomic():
        poll = Poll.objects.select_for_update().get(pk=poll.pk)
        existing = PayerPick.objects.filter(poll=poll).first()
        if existing:
            return existing

        order_votes = list(
            poll.votes.filter(is_skip=False, item__isnull=False, member__active=True)
            .select_related("member__user__profile")
            .order_by("member_id")
        )
        custom_members = list(
            poll.custom_items.filter(member__active=True)
            .select_related("member__user__profile")
            .order_by("member_id")
        )
        candidate_map: dict[int, Membership] = {v.member_id: v.member for v in order_votes}
        for ci in custom_members:
            candidate_map.setdefault(ci.member_id, ci.member)
        all_order_member_ids = sorted(candidate_map.keys())
        # When picking at poll creation (before anyone has voted), spin among all active members
        if not candidate_map:
            active_members = list(
                poll.group.memberships.filter(active=True)
                .select_related("user__profile")
                .order_by("joined_at", "id")
            )
            candidates = active_members
        else:
            candidates = [candidate_map[mid] for mid in all_order_member_ids]
        if exclude_member_ids:
            filtered = [m for m in candidates if m.id not in exclude_member_ids]
            if filtered:
                candidates = filtered

        if not candidates:
            return None

        now = timezone.now()

        # If this manual poll does NOT count toward turn order, don't consume anyone's turn
        # or touch catch-up/flags — BUT still exclude members who already paid in the current loop!
        if not poll.counts_toward_rotation:
            cycle = get_or_create_active_cycle(poll.group, schedule=poll.schedule)
            unpaid_ids = set(
                cycle.cycle_members.filter(
                    member_id__in=[m.id for m in candidates],
                    paid_poll__isnull=True,
                    paid_offline=False,
                ).values_list("member_id", flat=True)
            )
            eligible_pool = [m for m in candidates if m.id in unpaid_ids] or candidates
            chosen = manual_member if manual_member is not None else secrets.choice(eligible_pool)
            kind = PayerPick.Kind.MANUAL if manual_member is not None else PayerPick.Kind.REGULAR
            return PayerPick.objects.create(
                poll=poll,
                member=chosen,
                kind=kind,
                spinner_data=_build_spinner_data(eligible_pool if manual_member is None else candidates, chosen),
                overridden_by=actor if manual_member is not None else None,
                reason=reason or "Does not count toward turn order",
            )

        cycle = get_or_create_active_cycle(poll.group, schedule=poll.schedule)

        # Mark everyone who ordered today (and the chosen payer) as attended in the current cycle
        attended_ids = set(all_order_member_ids)
        if manual_member is not None:
            attended_ids.add(manual_member.id)
        if attended_ids:
            CycleMember.objects.filter(
                cycle=cycle, member_id__in=attended_ids
            ).update(attended=True)

        if manual_member is not None:
            chosen = manual_member
            kind = PayerPick.Kind.MANUAL
            cm = CycleMember.objects.filter(cycle=cycle, member=chosen).first()
            if cm and cm.paid_poll_id is None:
                cm.paid_poll = poll
                cm.save(update_fields=["paid_poll"])
        else:
            # 1. Catch-up turns (highest catchup_turns, then earliest catchup_since)
            catchup_pool = [m for m in candidates if m.catchup_turns > 0]
            if catchup_pool:
                max_turns = max(m.catchup_turns for m in catchup_pool)
                top_catchup = [m for m in catchup_pool if m.catchup_turns == max_turns]
                earliest = min(m.catchup_since or now for m in top_catchup)
                tied = [m for m in top_catchup if (m.catchup_since or now) == earliest]
                chosen = secrets.choice(tied)
                kind = PayerPick.Kind.CATCHUP
                chosen.catchup_turns -= 1
                if chosen.catchup_turns == 0:
                    chosen.catchup_since = None
                chosen.save(update_fields=["catchup_turns", "catchup_since"])
                spinner_pool = top_catchup
            else:
                # 2. Priority flag (oldest priority_flag_at first)
                priority_pool = [m for m in candidates if m.priority_flag]
                if priority_pool:
                    oldest_flag = min(m.priority_flag_at or now for m in priority_pool)
                    tied = [m for m in priority_pool if (m.priority_flag_at or now) == oldest_flag]
                    chosen = secrets.choice(tied)
                    kind = PayerPick.Kind.PRIORITY
                    chosen.priority_flag = False
                    chosen.priority_flag_at = None
                    chosen.save(update_fields=["priority_flag", "priority_flag_at"])
                    CycleMember.objects.filter(cycle=cycle, member=chosen, paid_poll__isnull=True).update(paid_poll=poll)
                    spinner_pool = priority_pool
                else:
                    # 3. Pending in current loop (random pick)
                    unpaid_ids = set(
                        cycle.cycle_members.filter(
                            member_id__in=[m.id for m in candidates],
                            paid_poll__isnull=True,
                            paid_offline=False,
                        ).values_list("member_id", flat=True)
                    )
                    regular_pool = [m for m in candidates if m.id in unpaid_ids]
                    if regular_pool:
                        chosen = secrets.choice(regular_pool)
                        kind = PayerPick.Kind.REGULAR
                        CycleMember.objects.filter(cycle=cycle, member=chosen).update(paid_poll=poll)
                        spinner_pool = regular_pool
                    else:
                        # 4. Loop carried over: everyone present already paid; pick longest ago
                        epoch = timezone.make_aware(timezone.datetime(1970, 1, 1))
                        oldest_paid = min(m.last_paid_at or epoch for m in candidates)
                        tied = [m for m in candidates if (m.last_paid_at or epoch) == oldest_paid]
                        chosen = secrets.choice(tied)
                        kind = PayerPick.Kind.CARRIED_OVER
                        spinner_pool = candidates

        CycleMember.objects.filter(cycle=cycle, member=chosen).update(attended=True)
        chosen.last_paid_at = now
        chosen.save(update_fields=["last_paid_at"])

        pick = PayerPick.objects.create(
            poll=poll,
            member=chosen,
            kind=kind,
            overridden_by=actor if manual_member else None,
            reason=reason,
            spinner_data=_build_spinner_data(spinner_pool if manual_member is None else candidates, chosen),
        )

        # Only close the cycle early if every active member in the group has paid;
        # otherwise wait until poll closes (when attendance is finalized).
        all_active_paid = not cycle.cycle_members.filter(
            member__active=True,
            paid_poll__isnull=True,
            paid_offline=False,
        ).exists()
        if poll.status == Poll.Status.CLOSED or all_active_paid:
            _maybe_close_cycle(cycle)
        return pick


def _offline_paid_datetime(offline_date):
    tz = timezone.get_current_timezone()
    return timezone.make_aware(datetime.combine(offline_date, time(12, 0)), tz)


def mark_member_paid_offline(
    group: Group,
    target_member: Membership,
    offline_date=None,
    note: str = "",
    actor=None,
    schedule=None,
) -> CycleMember:
    """
    Mark `target_member` as having paid offline in the current active cycle so they
    won't be picked again during this round.
    """
    with transaction.atomic():
        cycle = get_or_create_active_cycle(group, schedule=schedule)
        eff_date = offline_date or (timezone.localdate() - timedelta(days=1))
        cm, _ = CycleMember.objects.get_or_create(cycle=cycle, member=target_member)
        cm.attended = True
        cm.paid_offline = True
        cm.paid_offline_date = eff_date
        cm.paid_offline_note = (note or "Paid offline")[:120]
        cm.save(update_fields=["attended", "paid_offline", "paid_offline_date", "paid_offline_note"])

        offline_dt = _offline_paid_datetime(eff_date)
        if target_member.last_paid_at is None or target_member.last_paid_at < offline_dt:
            target_member.last_paid_at = offline_dt
            target_member.save(update_fields=["last_paid_at"])

        AuditLog.objects.create(
            group=group,
            actor=actor,
            action="mark_paid_offline",
            detail=f"{target_member.display_name} marked paid offline on {eff_date.isoformat()}: {cm.paid_offline_note}",
        )
        return cm


def unmark_member_paid_offline(
    group: Group,
    target_member: Membership,
    actor=None,
    schedule=None,
) -> None:
    with transaction.atomic():
        cycle = get_or_create_active_cycle(group, schedule=schedule)
        updated = CycleMember.objects.filter(cycle=cycle, member=target_member, paid_offline=True).update(
            paid_offline=False,
            paid_offline_date=None,
            paid_offline_note="",
        )
        if updated:
            AuditLog.objects.create(
                group=group,
                actor=actor,
                action="unmark_paid_offline",
                detail=f"{target_member.display_name} offline payment mark removed",
            )


def reset_rotation(group: Group, actor=None, reason: str = "") -> RotationCycle:
    """
    Reset the group's rotation/roll back to a fresh Round #1.
    Clears paid status, offline marks, catch-up turns, priority flags, and last_paid_at.
    Sets `rotation_reset_at` so future rebuild_rotation() calls ignore pre-reset test polls.
    Past bills and payment history are left untouched.
    """
    with transaction.atomic():
        group = Group.objects.select_for_update().get(pk=group.pk)
        now = timezone.now()
        group.rotation_reset_at = now
        group.save(update_fields=["rotation_reset_at"])

        group.cycles.all().delete()
        group.memberships.update(
            catchup_turns=0,
            catchup_since=None,
            priority_flag=False,
            priority_flag_at=None,
            last_paid_at=None,
        )

        first_cycle = None
        if group.rotation_scope == Group.RotationScope.SEPARATE:
            for sched in group.schedules.filter(active=True):
                c = get_or_create_active_cycle(group, schedule=sched)
                if first_cycle is None:
                    first_cycle = c
        if first_cycle is None:
            first_cycle = get_or_create_active_cycle(group)

        AuditLog.objects.create(
            group=group,
            actor=actor,
            action="rotation_reset",
            detail=reason or "Admin reset turn order / roll to Round #1",
        )
        return first_cycle


def repick_payer(
    poll: Poll,
    mode: str = "mark_absent",
    actor=None,
    reason: str = "",
    offline_date=None,
) -> PayerPick | None:
    """
    Admin-only re-pick. Refused if any non-payer payment on today's bill is confirmed.
    Modes:
      - mark_absent: removes old payer's vote, sets priority_flag, picks another payer
      - just_repick: excludes old payer from this pick only, no penalty
      - paid_offline: keeps old payer's vote in the bill split, marks them paid offline in
                      the current round so they won't be picked again, picks another payer
    """
    from .billing import generate_bill_for_poll

    with transaction.atomic():
        poll = Poll.objects.select_for_update().get(pk=poll.pk)
        bill = Bill.objects.filter(poll=poll).first()
        if bill and bill.is_locked:
            raise ValueError("Cannot re-pick after a payment on today's bill has been confirmed.")

        old_pick = PayerPick.objects.select_related("member").filter(poll=poll).first()
        if not old_pick:
            return pick_payer_for_poll(poll)

        old_member = old_pick.member
        old_kind = old_pick.kind

        if mode == "paid_offline":
            other_active = (
                poll.group.memberships.filter(active=True)
                .exclude(id=old_member.id)
                .exists()
            )
            if not other_active:
                raise ValueError(
                    "No other active members in this group to re-pick from. "
                    "You can mark them paid offline on the Turns page instead."
                )

        # Undo cycle payment / catchup deduction from old pick
        if old_kind == PayerPick.Kind.CATCHUP:
            old_member.catchup_turns += 1
            if old_member.catchup_since is None:
                old_member.catchup_since = timezone.now()
            old_member.save(update_fields=["catchup_turns", "catchup_since"])
        else:
            CycleMember.objects.filter(paid_poll=poll, member=old_member).update(paid_poll=None)

        if bill:
            bill.delete()
        old_pick.delete()

        exclude_ids = None
        if mode == "mark_absent":
            # Remove order & mark absent today, grant priority_flag (no extra turn)
            Vote.objects.filter(poll=poll, member=old_member).update(is_skip=True, item=None, quantity=1)
            old_member.priority_flag = True
            old_member.priority_flag_at = timezone.now()
            old_member.save(update_fields=["priority_flag", "priority_flag_at"])
        elif mode == "paid_offline":
            eff_date = offline_date or (poll.date - timedelta(days=1))
            cycle = get_or_create_active_cycle(poll.group, schedule=poll.schedule)
            cm, _ = CycleMember.objects.get_or_create(cycle=cycle, member=old_member)
            cm.attended = True
            cm.paid_poll = None
            cm.paid_offline = True
            cm.paid_offline_date = eff_date
            cm.paid_offline_note = (reason or "Paid offline")[:120]
            cm.save(update_fields=["attended", "paid_poll", "paid_offline", "paid_offline_date", "paid_offline_note"])
            offline_dt = _offline_paid_datetime(eff_date)
            if old_member.last_paid_at is None or old_member.last_paid_at < offline_dt:
                old_member.last_paid_at = offline_dt
                old_member.save(update_fields=["last_paid_at"])
            exclude_ids = {old_member.id}
        else:
            exclude_ids = {old_member.id}

        AuditLog.objects.create(
            group=poll.group,
            actor=actor,
            action="repick_payer",
            detail=f"Mode={mode}, previous={old_member.display_name}, reason={reason}",
        )

        new_pick = pick_payer_for_poll(poll, exclude_member_ids=exclude_ids)
        if new_pick and poll.status == Poll.Status.CLOSED:
            generate_bill_for_poll(poll)
        return new_pick


def rebuild_rotation(group: Group) -> None:
    """
    Pure replay of all non-deleted, closed polls that count toward turn order
    (since the group's last `rotation_reset_at`, if any).
    Preserves manual `paid_offline` marks from currently active cycles.
    """
    with transaction.atomic():
        group = Group.objects.select_for_update().get(pk=group.pk)

        # Preserve active-cycle offline payment marks across rebuilds
        preserved_offline: dict[tuple[int | None, int], tuple] = {}
        for cm in CycleMember.objects.filter(
            cycle__group=group,
            cycle__closed_at__isnull=True,
            paid_offline=True,
        ).select_related("cycle"):
            preserved_offline[(cm.cycle.schedule_id, cm.member_id)] = (
                cm.paid_offline_date,
                cm.paid_offline_note,
            )

        group.cycles.all().delete()
        group.memberships.update(
            catchup_turns=0,
            catchup_since=None,
            priority_flag=False,
            priority_flag_at=None,
            last_paid_at=None,
        )

        polls_qs = (
            Poll.objects.filter(
                group=group,
                deleted_at__isnull=True,
                status=Poll.Status.CLOSED,
                counts_toward_rotation=True,
            )
            .select_related("schedule", "payer_pick__member")
            .prefetch_related("votes")
            .order_by("date", "opens_at", "id")
        )
        if group.rotation_reset_at is not None:
            polls_qs = polls_qs.filter(
                Q(payer_pick__created_at__gte=group.rotation_reset_at)
                | Q(payer_pick__isnull=True, created_at__gte=group.rotation_reset_at)
            )
        polls = list(polls_qs)

        for poll in polls:
            pick = getattr(poll, "payer_pick", None)
            if not pick:
                continue
            order_member_ids = [v.member_id for v in poll.votes.all() if not v.is_skip and v.item_id]
            if not order_member_ids:
                continue
            cycle = get_or_create_active_cycle(group, schedule=poll.schedule)
            CycleMember.objects.filter(cycle=cycle, member_id__in=order_member_ids).update(attended=True)

            chosen = Membership.objects.get(pk=pick.member_id)
            if pick.kind == PayerPick.Kind.CATCHUP:
                if chosen.catchup_turns > 0:
                    chosen.catchup_turns -= 1
                    if chosen.catchup_turns == 0:
                        chosen.catchup_since = None
                    chosen.save(update_fields=["catchup_turns", "catchup_since"])
            elif pick.kind == PayerPick.Kind.PRIORITY:
                chosen.priority_flag = False
                chosen.priority_flag_at = None
                chosen.save(update_fields=["priority_flag", "priority_flag_at"])
                CycleMember.objects.filter(cycle=cycle, member=chosen, paid_poll__isnull=True).update(paid_poll=poll)
            elif pick.kind in (PayerPick.Kind.REGULAR, PayerPick.Kind.MANUAL):
                CycleMember.objects.filter(cycle=cycle, member=chosen, paid_poll__isnull=True).update(paid_poll=poll)

            chosen.last_paid_at = pick.created_at
            chosen.save(update_fields=["last_paid_at"])
            _maybe_close_cycle(cycle)

        # Re-apply preserved offline payment marks on active cycles
        for (sched_id, member_id), (off_date, off_note) in preserved_offline.items():
            member = Membership.objects.filter(pk=member_id, group=group, active=True).first()
            if not member:
                continue
            sched = group.schedules.filter(pk=sched_id).first() if sched_id else None
            cycle = get_or_create_active_cycle(group, schedule=sched)
            cm, _ = CycleMember.objects.get_or_create(cycle=cycle, member=member)
            if cm.paid_poll_id is None:
                cm.attended = True
                cm.paid_offline = True
                cm.paid_offline_date = off_date
                cm.paid_offline_note = off_note
                cm.save(update_fields=["attended", "paid_offline", "paid_offline_date", "paid_offline_note"])
                if off_date:
                    off_dt = _offline_paid_datetime(off_date)
                    if member.last_paid_at is None or member.last_paid_at < off_dt:
                        member.last_paid_at = off_dt
                        member.save(update_fields=["last_paid_at"])
