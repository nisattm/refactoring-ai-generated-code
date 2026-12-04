"""Entries, completion and rewards: points for loans, events and manual entries, and what follows from them."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from decimal import Decimal
from typing import NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.catalog.models import Book, Copy
from lms.core.errors import Conflict
from lms.core.money import ZERO, format_amount
from lms.fines import service as fines
from lms.fines.models import Fee
from lms.loans.models import Loan
from lms.notifications.service import notify_program
from lms.programs import ranking
from lms.programs.common import exists, get_or_404, not_active, record_event
from lms.programs.models import (
    BOOK_SOURCES,
    COMPLETED,
    COUNTED_STATUSES,
    LEFT,
    LEVEL_BRONZE,
    LEVEL_NONE,
    LEVELS,
    NOTIFIED_LEVELS,
    SOURCE_BONUS,
    SOURCE_EVENT,
    SOURCE_LOAN,
    SOURCE_MANUAL,
    Entry,
    Participation,
    Program,
    ProgramBook,
)
from lms.programs.programs import get_program_or_404
from lms.programs.rules import (
    BONUS_WEEKS,
    MANUAL_ENTRY_LIMIT,
    POINTS_EVENT,
    POINTS_FEATURED,
    POINTS_LATE,
    POINTS_MANUAL,
    POINTS_ON_TIME,
    POINTS_WEEKLY_BONUS,
    REWARD_REASON,
)


def get_participation_or_404(db: Session, participation_id: int) -> Participation:
    return get_or_404(db, Participation, participation_id, resource="participation", label="Participation")


def get_entry_or_404(db: Session, entry_id: int) -> Entry:
    return get_or_404(db, Entry, entry_id, resource="program_entry", label="Entry")


def _week_start(day: datetime.date) -> datetime.date:
    return day - datetime.timedelta(days=day.weekday())


# --- notification texts -------------------------------------------------------------------------


def _completed_text(program: Program, participation: Participation) -> str:
    return f'You completed the reading program "{program.name}" with {participation.books} books.'


def _level_reached_text(program: Program, level: str) -> str:
    return f'You reached the {level} level in the reading program "{program.name}".'


def _notify(
    db: Session, now: datetime.datetime, participation: Participation, program: Program, kind: str, text: str
) -> None:
    notify_program(db, now, participation.member_id, kind, text, program_id=program.id)


# --- totals -------------------------------------------------------------------------------------


def _entries_of(db: Session, participation_id: int) -> list[Entry]:
    """All entries of a participation, after pending changes were written."""
    db.flush()
    return list(db.scalars(sa.select(Entry).where(Entry.participation_id == participation_id)))


def recompute(db: Session, participation: Participation, program: Program) -> None:
    """Set ``points``, ``books`` and ``level`` from the entries.

    A completed participation never drops below ``bronze``, even when entries are removed."""
    entries = _entries_of(db, participation.id)
    participation.points = sum(e.points for e in entries)
    participation.books = len({e.book_id for e in entries if e.source in BOOK_SOURCES and e.book_id is not None})
    level = ranking.level_for(participation.books, program.goal_books)
    if participation.completed_at is not None and level == LEVEL_NONE:
        level = LEVEL_BRONZE
    participation.level = level


def _featured(db: Session, program_id: int, book_id: int) -> bool:
    return exists(
        db, sa.select(ProgramBook.id).where(ProgramBook.program_id == program_id, ProgramBook.book_id == book_id)
    )


def _has_book(db: Session, participation_id: int, book_id: int) -> bool:
    return exists(
        db,
        sa.select(Entry.id).where(
            Entry.participation_id == participation_id, Entry.source.in_(BOOK_SOURCES), Entry.book_id == book_id
        ),
    )


def _add_weekly_bonus(db: Session, now: datetime.datetime, participation: Participation, on: datetime.date) -> None:
    """Once per participation: a bonus when the book entries lie in 3 different calendar weeks."""
    db.flush()
    if exists(
        db,
        sa.select(Entry.id).where(Entry.participation_id == participation.id, Entry.source == SOURCE_BONUS),
    ):
        return
    days = db.scalars(
        sa.select(Entry.on)
        .where(Entry.participation_id == participation.id, Entry.source.in_(BOOK_SOURCES))
        .distinct()
    )
    weeks = {_week_start(day) for day in days}
    if len(weeks) >= BONUS_WEEKS:
        db.add(
            Entry(
                participation_id=participation.id,
                source=SOURCE_BONUS,
                points=POINTS_WEEKLY_BONUS,
                on=on,
                note="",
                created_at=now,
            )
        )


# --- completion ---------------------------------------------------------------------------------


def _reward(
    db: Session, now: datetime.datetime, actor: User, participation: Participation, program: Program
) -> Decimal:
    """Waive open, unpaid late fees in order while they fit into the rest of ``reward_waiver``."""
    left = program.reward_waiver
    waived = ZERO
    stmt = (
        sa.select(Fee)
        .where(Fee.member_id == participation.member_id, Fee.kind == "late_fee", Fee.status == "open")
        .order_by(Fee.created_on, Fee.id)
    )
    for fee in list(db.scalars(stmt)):
        if fee.paid_amount > ZERO or fee.amount > left:
            continue
        fines.waive_fee(db, now, actor, fee, REWARD_REASON)
        left -= fee.amount
        waived += fee.amount
    return waived


def _complete(
    db: Session, now: datetime.datetime, actor: User, participation: Participation, program: Program
) -> None:
    """Complete the participation: number it, waive fees as reward, record it and notify the member."""
    last = db.scalar(
        sa.select(sa.func.max(Participation.completion_no)).where(Participation.program_id == program.id)
    )
    participation.status = COMPLETED
    participation.completed_at = now
    participation.completion_no = (last or 0) + 1
    participation.reward_waived = _reward(db, now, actor, participation, program)
    recompute(db, participation, program)
    participation.top_level = participation.level
    details = {
        "program_id": program.id,
        "member_id": participation.member_id,
        "level": participation.level,
        "reward_waived": format_amount(participation.reward_waived),
    }
    record_event(db, now, actor.id, "program_completed", "program_participation", participation.id, details)
    _notify(db, now, participation, program, "program_completed", _completed_text(program, participation))


def _notify_new_levels(
    db: Session, now: datetime.datetime, participation: Participation, program: Program
) -> None:
    """Notify the member of every notified level (silver, gold) above the highest level reached before."""
    old = ranking.level_index(participation.top_level)
    new = ranking.level_index(participation.level)
    for level in LEVELS[old + 1 : new + 1]:
        if level in NOTIFIED_LEVELS:
            _notify(db, now, participation, program, "program_level_reached", _level_reached_text(program, level))
    if new > old:
        participation.top_level = participation.level


def settle(db: Session, now: datetime.datetime, actor: User, participation: Participation, program: Program) -> None:
    """Recompute the totals, then check completion, or the higher levels of a completed participation."""
    recompute(db, participation, program)
    if participation.completed_at is None:
        if participation.books >= program.goal_books:
            _complete(db, now, actor, participation, program)
        return
    _notify_new_levels(db, now, participation, program)


def add_entry(
    db: Session,
    now: datetime.datetime,
    actor: User,
    participation: Participation,
    program: Program,
    *,
    source: str,
    points: int,
    on: datetime.date,
    book_id: int | None = None,
    loan_id: int | None = None,
    event_id: int | None = None,
    note: str = "",
) -> Entry:
    """Create an entry (with the featured-book bonus), then add the weekly bonus, check completion and levels."""
    total = points
    if source in BOOK_SOURCES and book_id is not None and _featured(db, program.id, book_id):
        total += POINTS_FEATURED
    entry = Entry(
        participation_id=participation.id,
        source=source,
        book_id=book_id,
        loan_id=loan_id,
        event_id=event_id,
        points=total,
        on=on,
        note=note,
        created_at=now,
    )
    db.add(entry)
    if source in BOOK_SOURCES:
        _add_weekly_bonus(db, now, participation, on)
    settle(db, now, actor, participation, program)
    return entry


# --- automatic entries --------------------------------------------------------------------------


class RunningParticipation(NamedTuple):
    participation: Participation
    program: Program


def _running_participations(db: Session, member_id: int, day: datetime.date) -> list[RunningParticipation]:
    """The counted participations of a member in programs that run on ``day``."""
    stmt = (
        sa.select(Participation, Program)
        .join(Program, Program.id == Participation.program_id)
        .where(
            Participation.member_id == member_id,
            Participation.status.in_(COUNTED_STATUSES),
            Program.running_clause(day),
        )
        .order_by(Participation.id)
    )
    return [RunningParticipation(*row) for row in db.execute(stmt).tuples()]


def _eligible(
    participations: Iterable[RunningParticipation], now: datetime.datetime, branch_id: int
) -> list[RunningParticipation]:
    """Skip participations that joined after ``now`` and programs that belong to another branch."""
    return [
        item
        for item in participations
        if item.participation.joined_at <= now
        and (item.program.branch_id is None or item.program.branch_id == branch_id)
    ]


def on_loan_returned(db: Session, now: datetime.datetime, actor: User, loan: Loan) -> None:
    """A returned loan (not a lost one) counts its book once in every running program of the member.

    A late return gives fewer points than an on-time one."""
    day = now.date()
    book_id = db.scalar(sa.select(Copy.book_id).where(Copy.id == loan.copy_id))
    if book_id is None:
        return
    running = _running_participations(db, loan.member_id, day)
    for participation, program in _eligible(running, now, loan.branch_id):
        if _has_book(db, participation.id, book_id):
            continue
        late = loan.returned_on is not None and loan.returned_on > loan.due_date
        add_entry(
            db,
            now,
            actor,
            participation,
            program,
            source=SOURCE_LOAN,
            points=POINTS_LATE if late else POINTS_ON_TIME,
            on=day,
            book_id=book_id,
            loan_id=loan.id,
        )


def on_event_attended(
    db: Session, now: datetime.datetime, actor: User, member_id: int, event_id: int, branch_id: int
) -> None:
    """Attending an event gives points once per event in every running program of the member."""
    day = now.date()
    running = _running_participations(db, member_id, day)
    for participation, program in _eligible(running, now, branch_id):
        if exists(
            db, sa.select(Entry.id).where(Entry.participation_id == participation.id, Entry.event_id == event_id)
        ):
            continue
        add_entry(
            db, now, actor, participation, program, source=SOURCE_EVENT, points=POINTS_EVENT, on=day, event_id=event_id
        )


# --- manual entries -----------------------------------------------------------------------------


def _count_manual(db: Session, participation_id: int) -> int:
    count = db.scalar(
        sa.select(sa.func.count())
        .select_from(Entry)
        .where(Entry.participation_id == participation_id, Entry.source == SOURCE_MANUAL)
    )
    return count or 0


def _check_can_add_manual(
    db: Session, participation: Participation, program: Program, book: Book, today: datetime.date
) -> None:
    """The checks for a manual entry, in this order: left, program not running, book counted, manual limit."""
    if participation.status == LEFT:
        raise not_active(participation)
    if not program.is_running(today):
        raise Conflict("The program is not running", code="PROGRAM_NOT_RUNNING", details={"status": program.status})
    if _has_book(db, participation.id, book.id):
        raise Conflict("The book is already counted", code="BOOK_ALREADY_COUNTED", details={"book_id": book.id})
    if _count_manual(db, participation.id) >= MANUAL_ENTRY_LIMIT:
        raise Conflict(
            "The participation has too many manual entries",
            code="MANUAL_ENTRY_LIMIT",
            details={"limit": MANUAL_ENTRY_LIMIT},
        )


def add_manual(
    db: Session,
    now: datetime.datetime,
    actor: User,
    participation: Participation,
    program: Program,
    book: Book,
    note: str,
) -> Entry:
    """Add a manual entry for a book in a running program, within the limit of manual entries."""
    today = now.date()
    _check_can_add_manual(db, participation, program, book, today)
    entry = add_entry(
        db,
        now,
        actor,
        participation,
        program,
        source=SOURCE_MANUAL,
        points=POINTS_MANUAL,
        on=today,
        book_id=book.id,
        note=note,
    )
    db.flush()
    details = {
        "program_id": program.id,
        "participation_id": participation.id,
        "member_id": participation.member_id,
        "book_id": book.id,
        "points": entry.points,
    }
    record_event(db, now, actor.id, "program_entry_added", "program_entry", entry.id, details)
    return entry


def remove_manual(db: Session, now: datetime.datetime, actor: User, entry: Entry) -> None:
    """Remove a manual entry of a participation that has not left, and recompute its totals."""
    participation = get_participation_or_404(db, entry.participation_id)
    program = get_program_or_404(db, participation.program_id)
    if entry.source != SOURCE_MANUAL:
        raise Conflict("Only manual entries can be removed", code="ENTRY_NOT_MANUAL", details={"source": entry.source})
    if participation.status == LEFT:
        raise not_active(participation)
    entry_id, points, book_id = entry.id, entry.points, entry.book_id
    db.delete(entry)
    recompute(db, participation, program)
    details = {
        "program_id": program.id,
        "participation_id": participation.id,
        "member_id": participation.member_id,
        "book_id": book_id,
        "points": points,
    }
    record_event(db, now, actor.id, "program_entry_removed", "program_entry", entry_id, details)


# --- reading ------------------------------------------------------------------------------------


def entries_stmt(participation_id: int, source: str | None) -> sa.Select[tuple[Entry]]:
    """The entries of a participation (optionally of one ``source``), oldest first."""
    stmt = sa.select(Entry).where(Entry.participation_id == participation_id).order_by(Entry.created_at, Entry.id)
    if source is not None:
        stmt = stmt.where(Entry.source == source)
    return stmt


def book_titles(db: Session, entries: list[Entry]) -> dict[int, str]:
    ids = {e.book_id for e in entries if e.book_id is not None}
    if not ids:
        return {}
    rows = db.execute(sa.select(Book.id, Book.title).where(Book.id.in_(ids))).all()
    return {book_id: title for book_id, title in rows}
