"""Hooks and figures of the reading programs that other packages call.

The member and branch modules use the hooks (a member is deactivated, a branch is checked for open
programs, the member summary), and the reports module uses the programs report. The file imports only
models, rules, schemas, the shared helpers in ``common`` and the audit log, so that the other modules can use
it without import cycles."""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book
from lms.core.clock import LOCAL_TZ
from lms.core.money import ZERO, format_amount
from lms.programs.common import log_event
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


def branch_has_open_programs(db: Session, branch_id: int) -> bool:
    """Whether the branch has a draft or published program."""
    stmt = sa.select(Program.id).where(Program.branch_id == branch_id, Program.status.in_(OPEN_STATUSES))
    return db.scalar(stmt.limit(1)) is not None


def on_member_deactivated(db: Session, now: datetime.datetime, actor_user_id: int | None, member_id: int) -> None:
    """The ``active`` participations of the member become ``left``. Nobody is notified."""
    active = db.scalars(
        sa.select(Participation)
        .where(Participation.member_id == member_id, Participation.status == ACTIVE)
        .order_by(Participation.id)
    ).all()
    for participation in active:
        participation.mark_left(now, LEAVE_MEMBER_DEACTIVATED)
        log_event(
            db,
            now,
            actor_user_id,
            "program_left",
            "program_participation",
            participation.id,
            {
                "program_id": participation.program_id,
                "member_id": member_id,
                "leave_reason": LEAVE_MEMBER_DEACTIVATED,
            },
        )
    db.flush()


class _YearWindow(NamedTuple):
    start: datetime.datetime  # first moment of the year, UTC+03:00
    end: datetime.datetime  # first moment of the next year
    first_day: datetime.date
    last_day: datetime.date


def _year_window(now: datetime.datetime) -> _YearWindow:
    """The calendar year of ``now`` as date-times (UTC+03:00) and as dates."""
    return _YearWindow(
        start=datetime.datetime(now.year, 1, 1, tzinfo=LOCAL_TZ),
        end=datetime.datetime(now.year + 1, 1, 1, tzinfo=LOCAL_TZ),
        first_day=datetime.date(now.year, 1, 1),
        last_day=datetime.date(now.year, 12, 31),
    )


def _count(db: Session, *conditions: Any) -> int:
    count = db.scalar(sa.select(sa.func.count()).select_from(Participation).where(*conditions))
    return count or 0


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> ProgramSummaryOut:
    """The active participations of the member and the completions and points of the current year."""
    year = _year_window(now)
    active = _count(db, Participation.member_id == member_id, Participation.status == ACTIVE)
    completed = _count(
        db,
        Participation.member_id == member_id,
        Participation.completed_at >= year.start,
        Participation.completed_at < year.end,
    )
    points = db.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(Entry.points), 0))
        .join(Participation, Participation.id == Entry.participation_id)
        .where(
            Participation.member_id == member_id,
            Entry.on >= year.first_day,
            Entry.on <= year.last_day,
        )
    )
    return ProgramSummaryOut(active=active, completed_this_year=completed, points_this_year=int(points or 0))


# --- programs report ----------------------------------------------------------------------------


def report_stmt(first: datetime.date, last: datetime.date) -> sa.Select[tuple[Program]]:
    return (
        sa.select(Program)
        .where(Program.status.in_(OPEN_PROGRAM_STATUSES), Program.starts_on <= last, Program.ends_on >= first)
        .order_by(Program.starts_on, Program.id)
    )


def _format_rate(rate: Decimal) -> str:
    """A percentage with one decimal place, rounded half up (``"33.3"``)."""
    return format(rate.quantize(Decimal("0.1"), ROUND_HALF_UP), "f")


def _completion_rate(completed: int, counted: int) -> str:
    """The percentage of the counted participations that completed."""
    if not counted:
        return "0.0"
    return _format_rate(Decimal(completed) * 100 / Decimal(counted))


def _book_counts(db: Session, program_id: int) -> list[tuple[int, int]]:
    """``(book_id, number of entries)`` for each book counted in the program."""
    rows = db.execute(
        sa.select(Entry.book_id, sa.func.count())
        .join(Participation, Participation.id == Entry.participation_id)
        .where(Participation.program_id == program_id, Entry.source.in_(BOOK_SOURCES), Entry.book_id.is_not(None))
        .group_by(Entry.book_id)
    ).all()
    return [(book_id, count) for book_id, count in rows]


def _top_books(db: Session, book_counts: list[tuple[int, int]]) -> list[TopBookOut]:
    """The most counted books: most entries first, then the lower book id."""
    top = sorted(book_counts, key=lambda row: (-row[1], row[0]))[:TOP_BOOKS]
    if not top:
        return []
    rows = db.execute(sa.select(Book.id, Book.title).where(Book.id.in_([book_id for book_id, _ in top]))).all()
    titles = {book_id: title for book_id, title in rows}
    return [TopBookOut(book_id=book_id, title=titles.get(book_id, ""), count=count) for book_id, count in top]


def report_out(db: Session, program: Program) -> ProgramReportOut:
    rows = db.execute(
        sa.select(Participation.status, sa.func.count(), sa.func.coalesce(sa.func.sum(Participation.points), 0))
        .where(Participation.program_id == program.id)
        .group_by(Participation.status)
    ).all()
    counted = sum(n for status, n, _ in rows if status in COUNTED_STATUSES)
    completed = sum(n for status, n, _ in rows if status == COMPLETED)
    points = sum(int(total) for _, _, total in rows)
    waivers = db.scalars(sa.select(Participation.reward_waived).where(Participation.program_id == program.id))
    waived = sum(waivers, ZERO)
    book_counts = _book_counts(db, program.id)
    return ProgramReportOut(
        program_id=program.id,
        name=program.name,
        status=program.status,
        participants=counted,
        completed=completed,
        completion_rate=_completion_rate(completed, counted),
        books_counted=sum(count for _, count in book_counts),
        points=points,
        rewards_waived=format_amount(waived),
        top_books=_top_books(db, book_counts),
    )
