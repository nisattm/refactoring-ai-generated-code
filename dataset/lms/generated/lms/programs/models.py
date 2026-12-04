"""Reading program models: programs, featured books, participations and entries, with their status values."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from lms.core.db import Base
from lms.core.money import MoneyType
from lms.core.timeutil import TZDateTime

# --- levels -------------------------------------------------------------------------------------

LEVEL_NONE = "none"
LEVEL_BRONZE = "bronze"
LEVEL_SILVER = "silver"
LEVEL_GOLD = "gold"
LEVELS = (LEVEL_NONE, LEVEL_BRONZE, LEVEL_SILVER, LEVEL_GOLD)
# Levels that send a "level reached" notification when a completed participation climbs to them.
NOTIFIED_LEVELS = (LEVEL_SILVER, LEVEL_GOLD)

# --- audiences ----------------------------------------------------------------------------------

AUDIENCES = ("all", "students", "academics")

# --- program status -----------------------------------------------------------------------------

DRAFT = "draft"
PUBLISHED = "published"
CLOSED = "closed"
CANCELLED = "cancelled"
PROGRAM_STATUSES = (DRAFT, PUBLISHED, CLOSED, CANCELLED)
# Programs that can still be changed: not yet closed or cancelled.
OPEN_STATUSES = (DRAFT, PUBLISHED)
# Programs that members see (and the programs report lists): published or already closed.
OPEN_PROGRAM_STATUSES = (PUBLISHED, CLOSED)

# --- participation status -----------------------------------------------------------------------

ACTIVE = "active"
LEFT = "left"
COMPLETED = "completed"
PARTICIPATION_STATUSES = (ACTIVE, LEFT, COMPLETED)
# Participations that take part in the ranking and in the participant figures.
COUNTED_STATUSES = (ACTIVE, COMPLETED)

# --- why a participation was left ---------------------------------------------------------------

LEAVE_MEMBER_REQUEST = "member_request"
LEAVE_PROGRAM_CANCELLED = "program_cancelled"
LEAVE_MEMBER_DEACTIVATED = "member_deactivated"

# --- entry sources ------------------------------------------------------------------------------

SOURCE_LOAN = "loan"
SOURCE_MANUAL = "manual"
SOURCE_EVENT = "event"
SOURCE_BONUS = "bonus"
ENTRY_SOURCES = (SOURCE_LOAN, SOURCE_MANUAL, SOURCE_EVENT, SOURCE_BONUS)
# Sources that stand for a read book.
BOOK_SOURCES = (SOURCE_LOAN, SOURCE_MANUAL)


class Program(Base):
    __tablename__ = "programs"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(200))
    # Normalized name: unique among programs that are not ``cancelled``.
    name_key: Mapped[str] = mapped_column(sa.String(200), index=True)
    description: Mapped[str] = mapped_column(sa.String(1000), default="")
    branch_id: Mapped[int | None] = mapped_column(sa.ForeignKey("branches.id"), index=True, default=None)
    audience: Mapped[str] = mapped_column(sa.String(10), default="all")
    starts_on: Mapped[datetime.date] = mapped_column(sa.Date)
    ends_on: Mapped[datetime.date] = mapped_column(sa.Date)
    goal_books: Mapped[int]
    max_participants: Mapped[int | None] = mapped_column(default=None)
    reward_waiver: Mapped[Decimal] = mapped_column(MoneyType, default=Decimal("0.00"))
    status: Mapped[str] = mapped_column(sa.String(10), default=DRAFT, index=True)
    published_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    closed_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)

    def is_running(self, day: datetime.date) -> bool:
        """The program is ``published`` and ``day`` lies between ``starts_on`` and ``ends_on`` (both included)."""
        return self.status == PUBLISHED and self.starts_on <= day <= self.ends_on

    @classmethod
    def running_clause(cls, day: datetime.date) -> sa.ColumnElement[bool]:
        """The SQL form of :meth:`is_running`, for use in ``where`` clauses."""
        return sa.and_(cls.status == PUBLISHED, cls.starts_on <= day, cls.ends_on >= day)


class ProgramBook(Base):
    __tablename__ = "program_books"
    __table_args__ = (sa.UniqueConstraint("program_id", "book_id"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    program_id: Mapped[int] = mapped_column(sa.ForeignKey("programs.id"), index=True)
    book_id: Mapped[int] = mapped_column(sa.ForeignKey("books.id"), index=True)


class Participation(Base):
    __tablename__ = "program_participations"
    __table_args__ = (sa.UniqueConstraint("program_id", "member_id"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    program_id: Mapped[int] = mapped_column(sa.ForeignKey("programs.id"), index=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    status: Mapped[str] = mapped_column(sa.String(10), default=ACTIVE, index=True)
    joined_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    left_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    leave_reason: Mapped[str | None] = mapped_column(sa.String(20), default=None)
    public: Mapped[bool] = mapped_column(default=True)
    points: Mapped[int] = mapped_column(default=0)
    books: Mapped[int] = mapped_column(default=0)
    level: Mapped[str] = mapped_column(sa.String(6), default=LEVEL_NONE)
    completed_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    reward_waived: Mapped[Decimal] = mapped_column(MoneyType, default=Decimal("0.00"))
    # Not part of the API: order of completion in the program, the highest level reached
    # and the ending reminder already sent.
    completion_no: Mapped[int | None] = mapped_column(default=None)
    top_level: Mapped[str] = mapped_column(sa.String(6), default=LEVEL_NONE)
    reminded_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)

    def mark_left(self, now: datetime.datetime, reason: str) -> None:
        """The participation ends at ``now`` for ``reason``."""
        self.status = LEFT
        self.left_at = now
        self.leave_reason = reason

    def reactivate(self, public: bool | None) -> None:
        """A left participation becomes active again, with its entries; ``public`` is kept when ``None``."""
        self.status = ACTIVE
        self.left_at = None
        self.leave_reason = None
        if public is not None:
            self.public = public


class Entry(Base):
    __tablename__ = "program_entries"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    participation_id: Mapped[int] = mapped_column(sa.ForeignKey("program_participations.id"), index=True)
    source: Mapped[str] = mapped_column(sa.String(10))
    book_id: Mapped[int | None] = mapped_column(sa.ForeignKey("books.id"), index=True, default=None)
    loan_id: Mapped[int | None] = mapped_column(sa.ForeignKey("loans.id"), default=None)
    event_id: Mapped[int | None] = mapped_column(sa.ForeignKey("events.id"), default=None)
    points: Mapped[int]
    on: Mapped[datetime.date] = mapped_column("on_date", sa.Date)
    note: Mapped[str] = mapped_column(sa.String(200), default="")
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
