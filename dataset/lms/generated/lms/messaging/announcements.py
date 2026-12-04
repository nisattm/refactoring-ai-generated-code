"""Announcements: create, change, publish, withdraw, read and statistics."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.core.errors import Conflict, ValidationFailed
from lms.core.timeutil import format_datetime
from lms.members.models import Member
from lms.messaging import usage
from lms.messaging.common import check_active_branch, get_or_404, one_decimal
from lms.messaging.models import (
    ANNOUNCEMENT_DRAFT,
    ANNOUNCEMENT_PUBLISHED,
    ANNOUNCEMENT_WITHDRAWN,
    PRIORITY_IMPORTANT,
    Announcement,
    ReadMark,
)
from lms.messaging.rules import MAX_ANNOUNCEMENT_DAYS, PIN_LIMIT
from lms.messaging.schemas import AnnouncementOut, ReadOut, StatsOut, announcement_out
from lms.messaging.support import count, record_event, where_flag
from lms.notifications.service import notify_announcement


def get_announcement_or_404(db: Session, announcement_id: int) -> Announcement:
    return get_or_404(db, Announcement, announcement_id, "announcement")


def _status_error(announcement: Announcement) -> Conflict:
    return Conflict(
        "The announcement status does not allow this",
        code="INVALID_ANNOUNCEMENT_STATUS",
        details={"status": announcement.status},
    )


def _iso(value: Any) -> Any:
    """Date-times are written as text in audit details; other values pass unchanged."""
    return format_datetime(value) if isinstance(value, datetime.datetime) else value


def _event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    announcement: Announcement,
    details: dict[str, Any],
) -> None:
    record_event(db, now, actor.id, event, "announcement", announcement.id, details)


# --- validation ---------------------------------------------------------------------------------


def check_expiry(publish_at: datetime.datetime, expires_at: datetime.datetime | None) -> None:
    """``expires_at`` must be after ``publish_at`` and at most ``MAX_ANNOUNCEMENT_DAYS`` days after it."""
    if expires_at is None:
        return
    if expires_at <= publish_at:
        raise ValidationFailed.single("expires_at", "expires_at must be after publish_at")
    if expires_at - publish_at > datetime.timedelta(days=MAX_ANNOUNCEMENT_DAYS):
        raise ValidationFailed.single(
            "expires_at", f"expires_at must be at most {MAX_ANNOUNCEMENT_DAYS} days after publish_at"
        )


def check_branch(db: Session, branch_id: int | None) -> None:
    """The branch of an announcement: an unknown branch is ``422``, an inactive one ``409 BRANCH_INACTIVE``."""
    check_active_branch(db, "branch_id", branch_id)


# --- create and change --------------------------------------------------------------------------


def create_announcement(db: Session, now: datetime.datetime, actor: User, data: dict[str, Any]) -> Announcement:
    """A new ``draft``; ``publish_at`` defaults to now. The expiry time and the branch are checked first."""
    publish_at = data["publish_at"] if data["publish_at"] is not None else now
    check_expiry(publish_at, data["expires_at"])
    check_branch(db, data["branch_id"])
    announcement = Announcement(**{**data, "publish_at": publish_at}, status=ANNOUNCEMENT_DRAFT, created_at=now)
    db.add(announcement)
    db.flush()
    _event(
        db,
        now,
        actor,
        "announcement_created",
        announcement,
        {
            "title": announcement.title,
            "branch_id": announcement.branch_id,
            "audience": list(announcement.audience),
            "priority": announcement.priority,
            "pinned": announcement.pinned,
            "publish_at": _iso(announcement.publish_at),
            "expires_at": _iso(announcement.expires_at),
        },
    )
    return announcement


def _check_update(db: Session, announcement: Announcement, fields: dict[str, Any], now: datetime.datetime) -> None:
    """The change is allowed: the announcement is not withdrawn, the expiry time and the branch are valid, and the
    publication time of a live announcement does not change (checked in this order)."""
    if announcement.status == ANNOUNCEMENT_WITHDRAWN:
        raise _status_error(announcement)
    publish_at = fields.get("publish_at", announcement.publish_at)
    check_expiry(publish_at, fields.get("expires_at", announcement.expires_at))
    if "branch_id" in fields and fields["branch_id"] != announcement.branch_id:
        check_branch(db, fields["branch_id"])
    if "publish_at" in fields and fields["publish_at"] != announcement.publish_at and announcement.is_live(now):
        raise Conflict(
            "The publication time of a live announcement cannot change",
            code="ANNOUNCEMENT_LIVE",
            details={"publish_at": _iso(announcement.publish_at)},
        )


def _reset_reads(db: Session, announcement: Announcement) -> None:
    """Forget who has read the announcement, because its text changed."""
    db.execute(sa.delete(ReadMark).where(ReadMark.announcement_id == announcement.id))


def _apply(
    db: Session, now: datetime.datetime, actor: User, announcement: Announcement, fields: dict[str, Any]
) -> None:
    """Set the fields. A change of the text of a published announcement resets the read marks. Audit the change."""
    old = {name: getattr(announcement, name) for name in fields}
    diff = changes(old, fields)
    for name, value in fields.items():
        setattr(announcement, name, value)
    if announcement.status == ANNOUNCEMENT_PUBLISHED and ("title" in diff or "body" in diff):
        _reset_reads(db, announcement)
    if diff:
        details = {name: {"old": _iso(c["old"]), "new": _iso(c["new"])} for name, c in diff.items()}
        _event(db, now, actor, "announcement_updated", announcement, details)


def update_announcement(
    db: Session, now: datetime.datetime, actor: User, announcement: Announcement, fields: dict[str, Any]
) -> Announcement:
    """Change any subset of the fields of an announcement that is not withdrawn."""
    _check_update(db, announcement, fields, now)
    _apply(db, now, actor, announcement, fields)
    return announcement


# --- publish and withdraw -----------------------------------------------------------------------


def notify_audience(db: Session, now: datetime.datetime, announcement: Announcement) -> None:
    """One ``announcement`` notification for every member the announcement is for."""
    for member in usage.audience_members(db, announcement):
        notify_announcement(db, now, member.id, announcement.title, announcement_id=announcement.id)


def _announce(db: Session, now: datetime.datetime, announcement: Announcement) -> None:
    """An announcement that became live notifies its audience if it is important and has not expired."""
    if announcement.priority == PRIORITY_IMPORTANT and not announcement.is_expired(now):
        notify_audience(db, now, announcement)


def _same_branch(announcement: Announcement) -> sa.ColumnElement[bool]:
    """SQL: the announcement is for the same branch as ``announcement`` (or for all branches, if that one is)."""
    if announcement.branch_id is None:
        return Announcement.branch_id.is_(None)
    return Announcement.branch_id == announcement.branch_id


def _pinned_count(db: Session, announcement: Announcement, now: datetime.datetime) -> int:
    """The other pinned announcements of the same branch that are published and have not expired."""
    return count(
        db,
        sa.select(sa.func.count())
        .select_from(Announcement)
        .where(
            Announcement.id != announcement.id,
            Announcement.status == ANNOUNCEMENT_PUBLISHED,
            Announcement.pinned.is_(True),
            Announcement.not_expired_clause(now),
            _same_branch(announcement),
        ),
    )


def publish(db: Session, now: datetime.datetime, actor: User, announcement: Announcement) -> Announcement:
    """Publish a ``draft``. If its publication time has come it is live now, otherwise it is scheduled.

    An expired announcement cannot be published, and a pinned one only while the branch has fewer than ``PIN_LIMIT``
    other pinned announcements. An important announcement that is live notifies its audience.
    """
    if announcement.status != ANNOUNCEMENT_DRAFT:
        raise _status_error(announcement)
    if announcement.is_expired(now):
        raise Conflict(
            "The announcement has already expired",
            code="ANNOUNCEMENT_EXPIRED",
            details={"expires_at": _iso(announcement.expires_at)},
        )
    if announcement.pinned and _pinned_count(db, announcement, now) >= PIN_LIMIT:
        raise Conflict("Too many pinned announcements", code="PIN_LIMIT_REACHED", details={"limit": PIN_LIMIT})
    announcement.status = ANNOUNCEMENT_PUBLISHED
    scheduled = announcement.is_scheduled(now)
    if not scheduled:
        announcement.published_at = now
    _event(
        db,
        now,
        actor,
        "announcement_published",
        announcement,
        {"publish_at": _iso(announcement.publish_at), "scheduled": scheduled},
    )
    if not scheduled:
        _announce(db, now, announcement)
    return announcement


def withdraw(db: Session, now: datetime.datetime, actor: User, announcement: Announcement) -> Announcement:
    """Withdraw a ``published`` announcement."""
    if announcement.status != ANNOUNCEMENT_PUBLISHED:
        raise _status_error(announcement)
    announcement.status = ANNOUNCEMENT_WITHDRAWN
    announcement.withdrawn_at = now
    _event(db, now, actor, "announcement_withdrawn", announcement, {})
    return announcement


def release_due(db: Session, now: datetime.datetime) -> int:
    """Scheduled announcements that became live get ``published_at`` and notify. Returns how many were released."""
    due = db.scalars(
        sa.select(Announcement)
        .where(
            Announcement.status == ANNOUNCEMENT_PUBLISHED,
            Announcement.publish_at <= now,
            Announcement.published_at.is_(None),
        )
        .order_by(Announcement.id)
    ).all()
    for announcement in due:
        announcement.published_at = now
        _announce(db, now, announcement)
    db.flush()
    return len(due)


# --- reading ------------------------------------------------------------------------------------


def list_stmt(
    now: datetime.datetime,
    *,
    status: str | None,
    branch_id: int | None,
    live: bool | None,
    scheduled: bool | None,
) -> sa.Select[tuple[Announcement]]:
    """The announcements, newest id first, optionally filtered by status, branch, live and scheduled."""
    stmt = sa.select(Announcement).order_by(Announcement.id.desc())
    if status is not None:
        stmt = stmt.where(Announcement.status == status)
    if branch_id is not None:
        stmt = stmt.where(Announcement.branch_id == branch_id)
    stmt = where_flag(stmt, Announcement.live_clause(now), live)
    return where_flag(stmt, Announcement.scheduled_clause(now), scheduled)


def member_visible(announcement: Announcement, member: Member, now: datetime.datetime) -> bool:
    return announcement.is_live(now) and usage.is_for(announcement, member)


def member_out(db: Session, now: datetime.datetime, announcement: Announcement, read: bool) -> AnnouncementOut:
    """The member view of an announcement. ``db`` is unused; it stays because the API layer passes it."""
    return announcement_out(announcement, now, read=read)


def mark_read(db: Session, now: datetime.datetime, announcement: Announcement, member: Member) -> datetime.datetime:
    """A read mark exists once; repeating changes nothing. Returns the time of the first read."""
    mark = db.scalar(
        sa.select(ReadMark).where(ReadMark.announcement_id == announcement.id, ReadMark.member_id == member.id)
    )
    if mark is None:
        mark = ReadMark(announcement_id=announcement.id, member_id=member.id, read_at=now)
        db.add(mark)
        db.flush()
    return mark.read_at


def read_out(announcement: Announcement, read_at: datetime.datetime) -> ReadOut:
    return ReadOut(announcement_id=announcement.id, read_at=format_datetime(read_at))


def stats(db: Session, announcement: Announcement) -> StatsOut:
    """The size of the audience, the number of reads and the share of the audience that read, in percent."""
    audience_size = usage.audience_size(db, announcement)
    reads = count(
        db, sa.select(sa.func.count()).select_from(ReadMark).where(ReadMark.announcement_id == announcement.id)
    )
    rate = one_decimal(Decimal(reads) * 100 / Decimal(audience_size)) if audience_size else "0.0"
    return StatsOut(audience_size=audience_size, reads=reads, read_rate=rate)
