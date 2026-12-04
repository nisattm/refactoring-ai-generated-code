"""Access bans: create a ban for a member, look one up, lift it."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.common import get_or_404, record_event
from lms.access.models import CLOSED_BY_STAFF, AccessBan
from lms.access.rules import BAN_LENGTH_TEXT, MAX_BAN_DAYS
from lms.access.usage import open_visit_of_member
from lms.auth.models import User
from lms.core.errors import Conflict, ValidationFailed
from lms.members.models import Member
from lms.notifications.service import notify_access


def get_ban_or_404(db: Session, ban_id: int) -> AccessBan:
    return get_or_404(db, AccessBan, ban_id, label="Access ban", resource="access_ban")


def _check_dates(start: datetime.date, ends_on: datetime.date, today: datetime.date) -> None:
    """Both date problems are reported together in one validation error."""
    problems: list[dict[str, str]] = []
    if start < today:
        problems.append({"field": "starts_on", "problem": "starts_on must not be in the past"})
    if ends_on < start:
        problems.append({"field": "ends_on", "problem": "ends_on must not be before starts_on"})
    elif (ends_on - start).days > MAX_BAN_DAYS:
        problems.append({"field": "ends_on", "problem": f"ends_on must be {BAN_LENGTH_TEXT} after starts_on"})
    if problems:
        raise ValidationFailed(problems)


def _find_overlap(db: Session, member_id: int, start: datetime.date, ends_on: datetime.date) -> int | None:
    """The id of the first ban of the member that is not lifted and overlaps the dates, if any."""
    return db.scalar(
        sa.select(AccessBan.id)
        .where(AccessBan.member_id == member_id, AccessBan.overlaps_clause(start, ends_on))
        .order_by(AccessBan.id)
        .limit(1)
    )


def _record_created(db: Session, now: datetime.datetime, actor: User, ban: AccessBan) -> None:
    record_event(
        db,
        now,
        actor,
        "access_ban_created",
        "access_ban",
        ban.id,
        {
            "member_id": ban.member_id,
            "reason": ban.reason,
            "starts_on": ban.starts_on.isoformat(),
            "ends_on": ban.ends_on.isoformat(),
        },
    )


def _notify_banned(db: Session, now: datetime.datetime, ban: AccessBan) -> None:
    notify_access(
        db,
        now,
        ban.member_id,
        "access_banned",
        f"You are banned from entering the library until {ban.ends_on.isoformat()}.",
    )


def _close_open_visit(db: Session, now: datetime.datetime, member_id: int) -> None:
    visit = open_visit_of_member(db, member_id)
    if visit is not None:
        visit.close(now, CLOSED_BY_STAFF)


def create_ban(
    db: Session,
    now: datetime.datetime,
    actor: User,
    member: Member,
    reason: str,
    starts_on: datetime.date | None,
    ends_on: datetime.date,
) -> AccessBan:
    """A ban that starts today also ends the open visit of the member."""
    today = now.date()
    start = starts_on if starts_on is not None else today
    _check_dates(start, ends_on, today)
    overlapping = _find_overlap(db, member.id, start, ends_on)
    if overlapping is not None:
        raise Conflict("The ban overlaps another ban", code="BAN_OVERLAPS", details={"ban_id": overlapping})
    ban = AccessBan(member_id=member.id, reason=reason, starts_on=start, ends_on=ends_on, created_by=actor.id)
    db.add(ban)
    db.flush()
    _record_created(db, now, actor, ban)
    _notify_banned(db, now, ban)
    if start == today:
        _close_open_visit(db, now, member.id)
    return ban


def lift_ban(db: Session, now: datetime.datetime, actor: User, ban: AccessBan) -> AccessBan:
    """Lift a ban that is not lifted yet."""
    if ban.lifted_at is not None:
        raise Conflict("The ban is already lifted", code="BAN_ALREADY_LIFTED")
    ban.lifted_at = now
    record_event(db, now, actor, "access_ban_lifted", "access_ban", ban.id, {"member_id": ban.member_id})
    return ban
