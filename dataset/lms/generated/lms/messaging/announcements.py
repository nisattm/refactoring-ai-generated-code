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
from lms.messaging.events import record_event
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
    """Date-times as text for responses and audit details; other values stay as they are."""
    return format_datetime(value) if isinstance(value, datetime.datetime) else value


def _event(
    db: Session, now: datetime.datetime, actor: User, event: str, announcement: Announcement, details: dict[str, Any]
) -> None:
    record_event(db, now, actor.id, event, "announcement", announcement.id, details)


# --- validation ---------------------------------------------------------------------------------


def check_expiry(publish_at: datetime.datetime, expires_at: datetime.datetime | None) -> None:
    """``expires_at`` is after ``publish_at`` and at most ``MAX_ANNOUNCEMENT_DAYS`` days after it."""
    if expires_at is None:
        return
    if expires_at <= publish_at:
        raise ValidationFailed.single("expires_at", "expires_at must be after publish_at")
    if expires_at - publish_at > datetime.timedelta(days=MAX_ANNOUNCEMENT_DAYS):
        raise ValidationFailed.single(
            "expires_at", f"expires_at must be at most {MAX_ANNOUNCEMENT_DAYS} days after publish_at"
        )


def check_branch(db: Session, branch_id: int | None) -> None:
    """No branch is allowed; an unknown branch is ``422``, an inactive one ``409 BRANCH_INACTIVE``."""
    if branch_id is not None:
        check_active_branch(db, "branch_id", branch_id)


# --- create and change --------------------------------------------------------------------------


def create_announcement(db: Session, now: datetime.datetime, actor: User, data: dict[str, Any]) -> Announcement:
    """A new ``draft``; ``publish_at`` is ``now`` when it is not given."""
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


def _check_update(
    db: Session, now: datetime.datetime, announcement: Announcement, fields: dict[str, Any]
) -> None:
    """The checks of a change, in this order: status, expiry, branch, publication time of a live announcement."""
    if announcement.status == ANNOUNCEMENT_WITHDRAWN:
        raise _status_error(announcement)
    check_expiry(fields.get("publish_at", announcement.publish_at), fields.get("expires_at", announcement.expires_at))
    if "branch_id" in fields and fields["branch_id"] != announcement.branch_id:
        check_branch(db, fields["branch_id"])
    if "publish_at" in fields and fields["publish_at"] != announcement.publish_at and announcement.is_live(now):
        raise Conflict(
            "The publication time of a live announcement cannot change",
            code="ANNOUNCEMENT_LIVE",
            details={"publish_at": _iso(announcement.publish_at)},
        )


def _apply(announcement: Announcement, fields: dict[str, Any]) -> dict[str, Any]:
    """Set the fields and give the ones that changed (old and new value)."""
    diff = changes({name: getattr(announcement, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(announcement, name, value)
    return diff


def _reset_reads(db: Session, announcement: Announcement) -> None:
    """The read marks are removed, so that the announcement is unread again."""
    db.execute(sa.delete(ReadMark).where(ReadMark.announcement_id == announcement.id))


def update_announcement(
    db: Session, now: datetime.datetime, actor: User, announcement: Announcement, fields: dict[str, Any]
) -> Announcement:
    """Change fields of an announcement that is not withdrawn.

    A change of the title or body of a published announcement makes it unread again."""
    _check_update(db, now, announcement, fields)
    diff = _apply(announcement, fields)
    if announcement.status == ANNOUNCEMENT_PUBLISHED and ("title" in diff or "body" in diff):
        _reset_reads(db, announcement)
    if diff:
        _event(
            db,
            now,
            actor,
            "announcement_updated",
            announcement,
            {name: {"old": _iso(c["old"]), "new": _iso(c["new"])} for name, c in diff.items()},
        )
    return announcement


# --- publish and withdraw -----------------------------------------------------------------------


def notify_audience(db: Session, now: datetime.datetime, announcement: Announcement) -> None:
    """One ``announcement`` notification for every member the announcement is for."""
    for member in usage.audience_members(db, announcement):
        notify_announcement(db, now, member.id, announcement.title, announcement_id=announcement.id)


def _announce(db: Session, now: datetime.datetime, announcement: Announcement) -> None:
    """An announcement that became live notifies its audience when it is important and has not expired."""
    if announcement.priority == PRIORITY_IMPORTANT and not announcement.is_expired(now):
        notify_audience(db, now, announcement)


def _branch_clause(branch_id: int | None) -> sa.ColumnElement[bool]:
    """SQL: the announcement is for the branch, or for all branches when ``branch_id`` is ``None``."""
    return Announcement.branch_id.is_(None) if branch_id is None else Announcement.branch_id == branch_id


def _pinned_count(db: Session, announcement: Announcement, now: datetime.datetime) -> int:
    """The other pinned, published announcements of the same branch that have not expired."""
    stmt = (
        sa.select(sa.func.count())
        .select_from(Announcement)
        .where(
            Announcement.id != announcement.id,
            Announcement.status == ANNOUNCEMENT_PUBLISHED,
            Announcement.pinned.is_(True),
            Announcement.not_expired_clause(now),
            _branch_clause(announcement.branch_id),
        )
    )
    return db.scalar(stmt) or 0


def publish(db: Session, now: datetime.datetime, actor: User, announcement: Announcement) -> Announcement:
    """Publish a ``draft``. It is live at once when ``publish_at`` has come, otherwise it is scheduled."""
    if announcement.status != ANNOUNCEMENT_DRAFT:
        raise _status_error(announcement)
    if announcement.is_expired(now):
        raise Conflict(
            "The announcement has already expired",
            code="ANNOUNCEMENT_EXPIRED",
            details={"expires_at": _iso(announcement.expires_at)},
        )
    if announcement.pinned and _pinned_count(db, announcement, now) >= PIN_LIMIT:
        raise Conflict(
            "Too many pinned announcements",
            code="PIN_LIMIT_REACHED",
            details={"limit": PIN_LIMIT},
        )
    announcement.status = ANNOUNCEMENT_PUBLISHED
    released = announcement.publish_at <= now
    if released:
        announcement.published_at = now
    _event(
        db,
        now,
        actor,
        "announcement_published",
        announcement,
        {"publish_at": _iso(announcement.publish_at), "scheduled": not released},
    )
    if released:
        _announce(db, now, announcement)
    return announcement


def withdraw(db: Session, now: datetime.datetime, actor: User, announcement: Announcement) -> Announcement:
    """Withdraw a published announcement."""
    if announcement.status != ANNOUNCEMENT_PUBLISHED:
        raise _status_error(announcement)
    announcement.status = ANNOUNCEMENT_WITHDRAWN
    announcement.withdrawn_at = now
    _event(db, now, actor, "announcement_withdrawn", announcement, {})
    return announcement


def release_due(db: Session, now: datetime.datetime) -> int:
    """Scheduled announcements that became live get ``published_at`` and notify. Gives their number."""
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


def _flag(
    stmt: sa.Select[tuple[Announcement]], clause: sa.ColumnElement[bool], value: bool | None
) -> sa.Select[tuple[Announcement]]:
    """Keep the rows that match the clause (``True``) or do not match it (``False``); ``None`` keeps all."""
    if value is None:
        return stmt
    return stmt.where(clause if value else sa.not_(clause))


def list_stmt(
    now: datetime.datetime,
    *,
    status: str | None,
    branch_id: int | None,
    live: bool | None,
    scheduled: bool | None,
) -> sa.Select[tuple[Announcement]]:
    """All announcements, newest id first, with optional filters."""
    stmt = sa.select(Announcement).order_by(Announcement.id.desc())
    if status is not None:
        stmt = stmt.where(Announcement.status == status)
    if branch_id is not None:
        stmt = stmt.where(Announcement.branch_id == branch_id)
    stmt = _flag(stmt, Announcement.live_clause(now), live)
    return _flag(stmt, Announcement.scheduled_clause(now), scheduled)


def member_visible(announcement: Announcement, member: Member, now: datetime.datetime) -> bool:
    return announcement.is_live(now) and usage.is_for(announcement, member)


def member_out(
    db: Session,  # noqa: ARG001  (unused; kept because callers outside this module pass it)
    now: datetime.datetime,
    announcement: Announcement,
    read: bool,
) -> AnnouncementOut:
    return announcement_out(announcement, now, read=read)


def mark_read(db: Session, now: datetime.datetime, announcement: Announcement, member: Member) -> datetime.datetime:
    """A read mark exists once; repeating changes nothing."""
    mark = db.scalar(
        sa.select(ReadMark).where(ReadMark.announcement_id == announcement.id, ReadMark.member_id == member.id)
    )
    if mark is None:
        mark = ReadMark(announcement_id=announcement.id, member_id=member.id, read_at=now)
        db.add(mark)
        db.flush()
    return mark.read_at


def read_out(announcement: Announcement, read_at: datetime.datetime) -> ReadOut:
    return ReadOut(announcement_id=announcement.id, read_at=_iso(read_at))


def stats(db: Session, announcement: Announcement) -> StatsOut:
    """The size of the audience, the number of reads and the read rate in percent with one decimal."""
    audience_size = usage.audience_count(db, announcement)
    reads = (
        db.scalar(sa.select(sa.func.count()).select_from(ReadMark).where(ReadMark.announcement_id == announcement.id))
        or 0
    )
    rate = one_decimal(Decimal(reads) * 100 / Decimal(audience_size)) if audience_size else "0.0"
    return StatsOut(audience_size=audience_size, reads=reads, read_rate=rate)
