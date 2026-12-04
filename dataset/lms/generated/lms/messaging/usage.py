"""Hooks and figures of announcements and threads used by other modules (members, branches, users) and for audiences.

Imports only models, schemas and the audit log, so that the other modules can use it without import cycles."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.members.models import Member
from lms.messaging.auditing import record_event
from lms.messaging.models import (
    AUTHOR_STAFF,
    CLOSE_MEMBER_DEACTIVATED,
    STATUS_PUBLISHED,
    THREAD_CLOSED,
    Announcement,
    Message,
    ReadMark,
    Thread,
)
from lms.messaging.schemas import MessagesSummaryOut, audience_key


def scalar_count(db: Session, stmt: sa.Select[Any]) -> int:
    """The result of a ``count`` query; 0 when the database gives no row."""
    return db.scalar(stmt) or 0


# --- audiences ----------------------------------------------------------------------------------
# The audience of an announcement: the active members whose membership type is in ``audience`` and whose
# home branch is the branch of the announcement (any branch if the announcement has none).


def _audience_keys(announcement: Announcement) -> set[str]:
    return {audience_key(item) for item in announcement.audience}


def _branch_clause(home_branch_id: int | None) -> sa.ColumnElement[bool]:
    """The announcement is for all branches or for the branch ``home_branch_id``."""
    if home_branch_id is None:
        return Announcement.branch_id.is_(None)
    return sa.or_(Announcement.branch_id.is_(None), Announcement.branch_id == home_branch_id)


def _audience_includes(announcement: Announcement, membership_type: str) -> bool:
    return membership_type in _audience_keys(announcement)


def is_for(announcement: Announcement, member: Member) -> bool:
    """The member is ``active``, the type is in ``audience`` and the branch fits."""
    if member.status != "active":
        return False
    if not _audience_includes(announcement, member.membership_type):
        return False
    return announcement.branch_id is None or announcement.branch_id == member.home_branch_id


def _audience_filters(announcement: Announcement) -> list[sa.ColumnElement[bool]]:
    filters = [Member.status == "active", Member.membership_type.in_(sorted(_audience_keys(announcement)))]
    if announcement.branch_id is not None:
        filters.append(Member.home_branch_id == announcement.branch_id)
    return filters


def audience_members(db: Session, announcement: Announcement) -> list[Member]:
    """The members the announcement is for now, by id."""
    return list(db.scalars(sa.select(Member).where(*_audience_filters(announcement)).order_by(Member.id)))


def audience_count(db: Session, announcement: Announcement) -> int:
    """The number of members the announcement is for now."""
    return scalar_count(db, sa.select(sa.func.count()).select_from(Member).where(*_audience_filters(announcement)))


def live_stmt(now: datetime.datetime) -> sa.Select[tuple[Announcement]]:
    return sa.select(Announcement).where(Announcement.live_clause(now))


def _live_for(
    db: Session, now: datetime.datetime, status: str, membership_type: str, home_branch_id: int | None
) -> list[Announcement]:
    """The live announcements for a member with these values: pinned first, then newest first."""
    if status != "active":
        return []
    stmt = (
        live_stmt(now)
        .where(_branch_clause(home_branch_id))
        .order_by(Announcement.pinned.desc(), Announcement.publish_at.desc(), Announcement.id.desc())
    )
    return [a for a in db.scalars(stmt) if _audience_includes(a, membership_type)]


def live_for_member(db: Session, now: datetime.datetime, member: Member) -> list[Announcement]:
    """The live announcements for the member: pinned first, then newest ``publish_at`` first, then newest id."""
    return _live_for(db, now, member.status, member.membership_type, member.home_branch_id)


def read_ids(db: Session, member_id: int) -> set[int]:
    return set(db.scalars(sa.select(ReadMark.announcement_id).where(ReadMark.member_id == member_id)))


# --- thread figures -----------------------------------------------------------------------------


def open_thread_count(db: Session, member_id: int) -> int:
    """The number of threads of the member that are not closed."""
    return scalar_count(
        db,
        sa.select(sa.func.count()).select_from(Thread).where(Thread.member_id == member_id, Thread.not_closed_clause()),
    )


def unread_conditions(author: str) -> list[sa.ColumnElement[bool]]:
    """Messages of the author without ``read_at``; internal notes never count."""
    return [Message.author == author, Message.internal.is_(False), Message.read_at.is_(None)]


# --- hooks --------------------------------------------------------------------------------------


def branch_has_open_items(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """A thread that is not ``closed``, or a ``published`` announcement that has not expired.

    Scheduled announcements count too: they are published and not expired, although they are not live yet."""
    thread = sa.select(Thread.id).where(Thread.branch_id == branch_id, Thread.not_closed_clause())
    if db.scalar(thread.limit(1)) is not None:
        return True
    announcement = sa.select(Announcement.id).where(
        Announcement.branch_id == branch_id,
        Announcement.status == STATUS_PUBLISHED,
        Announcement.not_expired_clause(now),
    )
    return db.scalar(announcement.limit(1)) is not None


def close_thread(
    db: Session, now: datetime.datetime, actor_user_id: int | None, thread: Thread, reason: str
) -> None:
    thread.status = THREAD_CLOSED
    thread.closed_at = now
    thread.close_reason = reason
    record_event(
        db,
        now,
        actor_user_id,
        "thread_closed",
        "thread",
        thread.id,
        {"member_id": thread.member_id, "close_reason": reason},
    )


def on_member_deactivated(db: Session, now: datetime.datetime, actor_user_id: int | None, member_id: int) -> None:
    """The threads of the member that are not ``closed`` are closed. Nobody is notified."""
    threads = db.scalars(
        sa.select(Thread).where(Thread.member_id == member_id, Thread.not_closed_clause()).order_by(Thread.id)
    ).all()
    for thread in threads:
        close_thread(db, now, actor_user_id, thread, CLOSE_MEMBER_DEACTIVATED)
    db.flush()


def on_user_deactivated(db: Session, user_id: int) -> None:
    """The threads assigned to the user lose their assignee."""
    db.execute(sa.update(Thread).where(Thread.assigned_to == user_id).values(assigned_to=None))


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> MessagesSummaryOut:
    """Unread live announcements, threads that are not closed and unread staff replies of a member."""
    unread_announcements = 0
    # Only the columns the audience check needs are read, not the whole member.
    member = db.execute(
        sa.select(Member.status, Member.membership_type, Member.home_branch_id).where(Member.id == member_id)
    ).one_or_none()
    if member is not None:
        seen = read_ids(db, member_id)
        unread_announcements = sum(1 for a in _live_for(db, now, *member) if a.id not in seen)
    unread_replies = scalar_count(
        db,
        sa.select(sa.func.count())
        .select_from(Message)
        .join(Thread, Thread.id == Message.thread_id)
        .where(Thread.member_id == member_id, *unread_conditions(AUTHOR_STAFF)),
    )
    return MessagesSummaryOut(
        unread_announcements=unread_announcements,
        open_threads=open_thread_count(db, member_id),
        unread_replies=unread_replies,
    )
