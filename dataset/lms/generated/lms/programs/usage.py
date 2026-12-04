"""Hooks and figures of the reading programs that other modules call: the members and branches modules, and the
programs report.

Imports only models, schemas and the audit log (through ``common`` and ``rules``, which import nothing else), so
that the other modules can use it without import cycles."""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book
from lms.core.clock import LOCAL_TZ
from lms.core.money import ZERO, format_amount
from lms.programs.common import exists, record_event
from lms.programs.models import (
    ACTIVE,
    BOOK_SOURCES,
    COMPLETED,
    COUNTED_STATUSES,
    LEAVE_MEMBER_DEACTIVATED,
    OPEN_PROGRAM_STATUSES,
    OPEN_STATUSES,
    Entry,
    Participation,
    Program,
)
from lms.programs.rules import TOP_BOOKS
from lms.programs.schemas import ProgramReportOut, ProgramSummaryOut, TopBookOut

_RATE_STEP = Decimal("0.1")


def branch_has_open_programs(db: Session, branch_id: int) -> bool:
    """Whether the branch has a draft or published program."""
    return exists(db, sa.select(Program.id).where(Program.branch_id == branch_id, Program.status.in_(OPEN_STATUSES)))


def on_member_deactivated(db: Session, now: datetime.datetime, actor_user_id: int | None, member_id: int) -> None:
    """The ``active`` participations of a deactivated member become ``left``. Nobody is notified."""
    active = db.scalars(
        sa.select(Participation)
        .where(Participation.member_id == member_id, Participation.status == ACTIVE)
        .order_by(Participation.id)
    ).all()
    for participation in active:
        participation.mark_left(now, LEAVE_MEMBER_DEACTIVATED)
        details = {
            "program_id": participation.program_id,
            "member_id": member_id,
            "leave_reason": LEAVE_MEMBER_DEACTIVATED,
        }
        record_event(db, now, actor_user_id, "program_left", "program_participation", participation.id, details)
    db.flush()


class _YearWindow(NamedTuple):
    """The calendar year of ``now``: as time stamps (``[start_at, end_at)``) and as dates (``[first, last]``)."""

    start_at: datetime.datetime
    end_at: datetime.datetime
    first: datetime.date
    last: datetime.date


def _year_window(now: datetime.datetime) -> _YearWindow:
    return _YearWindow(
        start_at=datetime.datetime(now.year, 1, 1, tzinfo=LOCAL_TZ),
        end_at=datetime.datetime(now.year + 1, 1, 1, tzinfo=LOCAL_TZ),
        first=datetime.date(now.year, 1, 1),
        last=datetime.date(now.year, 12, 31),
    )


def _count(db: Session, *conditions: Any) -> int:
    """The number of participations that match all ``conditions``."""
    return db.scalar(sa.select(sa.func.count()).select_from(Participation).where(*conditions)) or 0


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> ProgramSummaryOut:
    """The active participations of a member, and the completions and points of the current year."""
    year = _year_window(now)
    active = _count(db, Participation.member_id == member_id, Participation.status == ACTIVE)
    completed = _count(
        db,
        Participation.member_id == member_id,
        Participation.completed_at >= year.start_at,
        Participation.completed_at < year.end_at,
    )
    points = db.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(Entry.points), 0))
        .join(Participation, Participation.id == Entry.participation_id)
        .where(Participation.member_id == member_id, Entry.on >= year.first, Entry.on <= year.last)
    )
    return ProgramSummaryOut(active=active, completed_this_year=completed, points_this_year=int(points or 0))


# --- programs report ----------------------------------------------------------------------------


def report_stmt(first: datetime.date, last: datetime.date) -> sa.Select[tuple[Program]]:
    """The published and closed programs that overlap the period from ``first`` to ``last``."""
    return (
        sa.select(Program)
        .where(Program.status.in_(OPEN_PROGRAM_STATUSES), Program.starts_on <= last, Program.ends_on >= first)
        .order_by(Program.starts_on, Program.id)
    )


def _format_percent(value: Decimal) -> str:
    """``value`` rounded half up to one decimal place, as plain text."""
    return format(value.quantize(_RATE_STEP, ROUND_HALF_UP), "f")


def _completion_rate(completed: int, counted: int) -> str:
    """The share of completed participations among the counted ones, in percent."""
    if not counted:
        return "0.0"
    return _format_percent(Decimal(completed) * 100 / Decimal(counted))


def _top_books(db: Session, program_id: int) -> tuple[list[TopBookOut], int]:
    """The ``TOP_BOOKS`` most counted books (ties by lower book id), and the number of counted books in total."""
    per_book = db.execute(
        sa.select(Entry.book_id, sa.func.count())
        .join(Participation, Participation.id == Entry.participation_id)
        .where(Participation.program_id == program_id, Entry.source.in_(BOOK_SOURCES), Entry.book_id.is_not(None))
        .group_by(Entry.book_id)
    ).all()
    top = sorted(per_book, key=lambda row: (-row[1], row[0]))[:TOP_BOOKS]
    titles: dict[int, str] = {}
    if top:
        rows = db.execute(sa.select(Book.id, Book.title).where(Book.id.in_([book_id for book_id, _ in top]))).all()
        titles = {book_id: title for book_id, title in rows}
    top_books = [TopBookOut(book_id=book_id, title=titles.get(book_id, ""), count=count) for book_id, count in top]
    return top_books, sum(count for _, count in per_book)


def report_out(db: Session, program: Program) -> ProgramReportOut:
    """The figures of one program: participants, completion rate, counted books, points, rewards and top books."""
    rows = db.execute(
        sa.select(Participation.status, sa.func.count(), sa.func.coalesce(sa.func.sum(Participation.points), 0))
        .where(Participation.program_id == program.id)
        .group_by(Participation.status)
    ).all()
    counted = sum(n for status, n, _ in rows if status in COUNTED_STATUSES)
    completed = sum(n for status, n, _ in rows if status == COMPLETED)
    points = sum(int(total) for _, _, total in rows)
    waived = sum(
        db.scalars(sa.select(Participation.reward_waived).where(Participation.program_id == program.id)), ZERO
    )
    top_books, books_counted = _top_books(db, program.id)
    return ProgramReportOut(
        program_id=program.id,
        name=program.name,
        status=program.status,
        participants=counted,
        completed=completed,
        completion_rate=_completion_rate(completed, counted),
        books_counted=books_counted,
        points=points,
        rewards_waived=format_amount(waived),
        top_books=top_books,
    )
