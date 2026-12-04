"""Announcement and message thread models, with the value constants and the live, scheduled and overdue rules."""

from __future__ import annotations

import datetime
from typing import Literal, get_args

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from lms.core.db import Base
from lms.core.timeutil import TZDateTime

MEMBERSHIP_TYPES = ("student", "academic", "staff", "guest")

# --- value constants ----------------------------------------------------------------------------
# The Literal types are the single place that lists the allowed values; the tuples are derived from them.

Category = Literal["general", "loan", "fee", "room", "other"]
Priority = Literal["normal", "important"]
AnnouncementStatus = Literal["draft", "published", "withdrawn"]
ThreadStatus = Literal["open", "answered", "closed"]

CATEGORIES: tuple[str, ...] = get_args(Category)
PRIORITIES: tuple[str, ...] = get_args(Priority)
ANNOUNCEMENT_STATUSES: tuple[str, ...] = get_args(AnnouncementStatus)
THREAD_STATUSES: tuple[str, ...] = get_args(ThreadStatus)

PRIORITY_NORMAL = "normal"
PRIORITY_IMPORTANT = "important"

ANNOUNCEMENT_DRAFT = "draft"
ANNOUNCEMENT_PUBLISHED = "published"
ANNOUNCEMENT_WITHDRAWN = "withdrawn"

THREAD_OPEN = "open"
THREAD_ANSWERED = "answered"
THREAD_CLOSED = "closed"

AUTHOR_MEMBER = "member"
AUTHOR_STAFF = "staff"

CLOSE_MEMBER_REQUEST = "member_request"
CLOSE_STAFF_REQUEST = "staff_request"
CLOSE_INACTIVE = "inactive"
CLOSE_MEMBER_DEACTIVATED = "member_deactivated"


class Announcement(Base):
    __tablename__ = "announcements"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(sa.String(200))
    body: Mapped[str] = mapped_column(sa.String(5000))
    branch_id: Mapped[int | None] = mapped_column(sa.ForeignKey("branches.id"), index=True, default=None)
    # The audience as sent by the client (a list of membership types).
    audience: Mapped[list[str]] = mapped_column(sa.JSON)
    priority: Mapped[str] = mapped_column(sa.String(10), default=PRIORITY_NORMAL)
    pinned: Mapped[bool] = mapped_column(default=False)
    publish_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    expires_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    status: Mapped[str] = mapped_column(sa.String(10), default=ANNOUNCEMENT_DRAFT, index=True)
    published_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    withdrawn_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)

    def is_expired(self, now: datetime.datetime) -> bool:
        """The announcement has an expiry time that is not after ``now``."""
        return self.expires_at is not None and self.expires_at <= now

    def is_live(self, now: datetime.datetime) -> bool:
        """The announcement is published, its publication time has come and it has not expired."""
        return self.status == ANNOUNCEMENT_PUBLISHED and self.publish_at <= now and not self.is_expired(now)

    def is_scheduled(self, now: datetime.datetime) -> bool:
        """The announcement is published but its publication time has not come yet."""
        return self.status == ANNOUNCEMENT_PUBLISHED and self.publish_at > now

    @classmethod
    def not_expired_clause(cls, now: datetime.datetime) -> sa.ColumnElement[bool]:
        """SQL: there is no expiry time, or it is after ``now``."""
        return sa.or_(cls.expires_at.is_(None), cls.expires_at > now)

    @classmethod
    def live_clause(cls, now: datetime.datetime) -> sa.ColumnElement[bool]:
        """SQL form of `is_live`."""
        return sa.and_(cls.status == ANNOUNCEMENT_PUBLISHED, cls.publish_at <= now, cls.not_expired_clause(now))

    @classmethod
    def scheduled_clause(cls, now: datetime.datetime) -> sa.ColumnElement[bool]:
        """SQL form of `is_scheduled`."""
        return sa.and_(cls.status == ANNOUNCEMENT_PUBLISHED, cls.publish_at > now)


class ReadMark(Base):
    __tablename__ = "announcement_reads"
    __table_args__ = (sa.UniqueConstraint("announcement_id", "member_id"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    announcement_id: Mapped[int] = mapped_column(sa.ForeignKey("announcements.id"), index=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    read_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)


class Thread(Base):
    __tablename__ = "threads"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    branch_id: Mapped[int] = mapped_column(sa.ForeignKey("branches.id"), index=True)
    subject: Mapped[str] = mapped_column(sa.String(200))
    category: Mapped[str] = mapped_column(sa.String(10), default="general")
    loan_id: Mapped[int | None] = mapped_column(sa.ForeignKey("loans.id"), default=None)
    fee_id: Mapped[int | None] = mapped_column(sa.ForeignKey("fees.id"), default=None)
    status: Mapped[str] = mapped_column(sa.String(10), default=THREAD_OPEN, index=True)
    assigned_to: Mapped[int | None] = mapped_column(sa.ForeignKey("users.id"), index=True, default=None)
    due_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    close_reason: Mapped[str | None] = mapped_column(sa.String(20), default=None)
    rating: Mapped[int | None] = mapped_column(default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    closed_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    first_reply_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)

    def is_overdue(self, now: datetime.datetime) -> bool:
        """The thread is open, has a response due time and ``now`` is after it."""
        return self.status == THREAD_OPEN and self.due_at is not None and now > self.due_at

    @classmethod
    def overdue_clause(cls, now: datetime.datetime) -> sa.ColumnElement[bool]:
        """SQL form of `is_overdue`."""
        return sa.and_(cls.status == THREAD_OPEN, cls.due_at.is_not(None), cls.due_at < now)

    @classmethod
    def not_closed_clause(cls) -> sa.ColumnElement[bool]:
        """SQL: the thread is not closed."""
        return cls.status != THREAD_CLOSED


class Message(Base):
    __tablename__ = "thread_messages"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[int] = mapped_column(sa.ForeignKey("threads.id"), index=True)
    author: Mapped[str] = mapped_column(sa.String(10))
    user_id: Mapped[int | None] = mapped_column(sa.ForeignKey("users.id"), default=None)
    body: Mapped[str] = mapped_column(sa.String(2000))
    internal: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    read_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
