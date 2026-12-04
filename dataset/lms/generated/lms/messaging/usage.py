"""Hooks and figures of the messaging package used by other modules (members, branches, users) and for audiences.

Imports only models, schemas and the audit log (the audit log through ``support.py``, which imports nothing else),
so that the other modules can use it without import cycles."""

from __future__ import annotations

import datetime
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.members.models import Member
from lms.messaging.models import (
    ANNOUNCEMENT_PUBLISHED,
    AUTHOR_STAFF,
    CLOSE_MEMBER_DEACTIVATED,
    THREAD_CLOSED,
    Announcement,
    Message,
    ReadMark,
    Thread,
)
from lms.messaging.schemas import MessagesSummaryOut, audience_key
from lms.messaging.support import count, record_event

_ACTIVE = "active"


# --- audiences ----------------------------------------------------------------------------------


def _targets_type(announcement: Announcement, membership_type: str) -> bool:
    """The membership type is one of the audience keys of the announcement."""
    return membership_type in {audience_key(item) for item in announcement.audience}


def is_for(announcement: Announcement, member: Member) -> bool:
    """The member is ``active``, the type is in ``audience`` and the branch fits."""
    if member.status != _ACTIVE:
        return False
    if not _targets_type(announcement, member.membership_type):
        return False
    return announcement.branch_id is None or announcement.branch_id == member.home_branch_id


def _audience_clauses(announcement: Announcement) -> list[sa.ColumnElement[bool]]:
    """SQL form of :func:`is_for` for all members."""
    clauses = [
        Member.status == _ACTIVE,
        Member.membership_type.in_(sorted({audience_key(item) for item in announcement.audience})),
    ]
    if announcement.branch_id is not None:
        clauses.append(Member.home_branch_id == announcement.branch_id)
    return clauses


def audience_members(db: Session, announcement: Announcement) -> list[Member]:
    """The members the announcement is for now, by id."""
    return list(db.scalars(sa.select(Member).where(*_audience_clauses(announcement)).order_by(Member.id)))


def audience_size(db: Session, announcement: Announcement) -> int:
    """The number of members the announcement is for now."""
    return count(db, sa.select(sa.func.count()).select_from(Member).where(*_audience_clauses(announcement)))


def live_stmt(now: datetime.datetime) -> sa.Select[tuple[Announcement]]:
    return sa.select(Announcement).where(Announcement.live_clause(now))


class _Viewer(NamedTuple):
    """The facts about a member that decide which announcements the member sees."""

    status: str
    membership_type: str
    home_branch_id: int | None


def _live_for_viewer(
    db: Session, now: datetime.datetime, viewer: _Viewer, *conditions: sa.ColumnElement[bool]
) -> list[Announcement]:
    """The live announcements for the viewer that also meet ``conditions``, in the order of the member feed.

    The branch is filtered in SQL; only the audience key is checked in Python.
    """
    if viewer.status != _ACTIVE:
        return []
    stmt = (
        live_stmt(now)
        .where(
            sa.or_(Announcement.branch_id.is_(None), Announcement.branch_id == viewer.home_branch_id),
            *conditions,
        )
        .order_by(Announcement.pinned.desc(), Announcement.publish_at.desc(), Announcement.id.desc())
    )
    return [a for a in db.scalars(stmt) if _targets_type(a, viewer.membership_type)]


def live_for_member(db: Session, now: datetime.datetime, member: Member) -> list[Announcement]:
    """The live announcements for the member: pinned first, then newest publication time first, then newest id."""
    return _live_for_viewer(db, now, _Viewer(member.status, member.membership_type, member.home_branch_id))


def read_ids(db: Session, member_id: int) -> set[int]:
    return set(db.scalars(sa.select(ReadMark.announcement_id).where(ReadMark.member_id == member_id)))


# --- threads ------------------------------------------------------------------------------------


def open_thread_count(db: Session, member_id: int) -> int:
    """The number of threads of the member that are not ``closed``."""
    stmt = (
        sa.select(sa.func.count())
        .select_from(Thread)
        .where(Thread.member_id == member_id, Thread.not_closed_clause())
    )
    return count(db, stmt)


def unread_messages_of(author: str) -> list[sa.ColumnElement[bool]]:
    """The conditions of a message of ``author`` that the other side has not read; internal notes never count."""
    return [Message.author == author, Message.internal.is_(False), Message.read_at.is_(None)]


def _event(
    db: Session, now: datetime.datetime, actor_user_id: int | None, event: str, thread: Thread, details: dict[str, Any]
) -> None:
    record_event(db, now, actor_user_id, event, "thread", thread.id, details)


def close_thread(db: Session, now: datetime.datetime, actor_user_id: int | None, thread: Thread, reason: str) -> None:
    thread.status = THREAD_CLOSED
    thread.closed_at = now
    thread.close_reason = reason
    _event(db, now, actor_user_id, "thread_closed", thread, {"member_id": thread.member_id, "close_reason": reason})


# --- hooks --------------------------------------------------------------------------------------


def branch_has_open_items(db: Session, branch_id: int, now: datetime.datetime) -> bool:
    """The branch has a thread that is not ``closed`` or a ``published`` announcement that has not expired.

    A scheduled announcement (published, but not yet live) counts too, because it is published and not expired.
    """
    thread = sa.select(Thread.id).where(Thread.branch_id == branch_id, Thread.not_closed_clause())
    if db.scalar(thread.limit(1)) is not None:
        return True
    announcement = sa.select(Announcement.id).where(
        Announcement.branch_id == branch_id,
        Announcement.status == ANNOUNCEMENT_PUBLISHED,
        Announcement.not_expired_clause(now),
    )
    return db.scalar(announcement.limit(1)) is not None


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


def _unread_announcements(db: Session, now: datetime.datetime, member_id: int) -> int:
    """The live announcements for the member that the member has not read."""
    row = db.execute(
        sa.select(Member.status, Member.membership_type, Member.home_branch_id).where(Member.id == member_id)
    ).first()
    if row is None:
        return 0
    read = sa.select(ReadMark.announcement_id).where(ReadMark.member_id == member_id)
    return len(_live_for_viewer(db, now, _Viewer(*row), Announcement.id.not_in(read)))


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> MessagesSummaryOut:
    """The unread announcements, the open threads and the unread staff replies of the member."""
    unread_replies = count(
        db,
        sa.select(sa.func.count())
        .select_from(Message)
        .join(Thread, Thread.id == Message.thread_id)
        .where(Thread.member_id == member_id, *unread_messages_of(AUTHOR_STAFF)),
    )
    return MessagesSummaryOut(
        unread_announcements=_unread_announcements(db, now, member_id),
        open_threads=open_thread_count(db, member_id),
        unread_replies=unread_replies,
    )
