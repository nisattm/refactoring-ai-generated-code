"""Entries of a participation (sections 34.6 and 34.7); totals and completion are in ``completion``."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.catalog.models import Book, Copy
from lms.core.errors import Conflict, NotFound
from lms.loans.models import Loan
from lms.programs import lookups
from lms.programs.auditing import log_entry
from lms.programs.completion import recompute, settle
from lms.programs.errors import participation_not_active
from lms.programs.models import (
    BOOK_SOURCES,
    COUNTED_STATUSES,
    Entry,
    Participation,
    Program,
    ProgramBook,
    running_clause,
)
from lms.programs.rules import (
    BONUS_WEEKS,
    MANUAL_ENTRY_LIMIT,
    POINTS_EVENT,
    POINTS_FEATURED,
    POINTS_LATE,
    POINTS_MANUAL,
    POINTS_ON_TIME,
    POINTS_WEEKLY_BONUS,
)


def get_participation_or_404(db: Session, participation_id: int) -> Participation:
    participation = db.get(Participation, participation_id)
    if participation is None:
        raise NotFound(
            f"Participation {participation_id} does not exist",
            details={"resource": "participation", "id": participation_id},
        )
    return participation


def get_entry_or_404(db: Session, entry_id: int) -> Entry:
    entry = db.get(Entry, entry_id)
    if entry is None:
        raise NotFound(f"Entry {entry_id} does not exist", details={"resource": "program_entry", "id": entry_id})
    return entry


def _week_start(day: datetime.date) -> datetime.date:
    return day - datetime.timedelta(days=day.weekday())


def _featured(db: Session, program_id: int, book_id: int) -> bool:
    stmt = sa.select(ProgramBook.id).where(ProgramBook.program_id == program_id, ProgramBook.book_id == book_id)
    return db.scalar(stmt.limit(1)) is not None


def _has_book(db: Session, participation_id: int, book_id: int) -> bool:
    stmt = sa.select(Entry.id).where(
        Entry.participation_id == participation_id, Entry.source.in_(BOOK_SOURCES), Entry.book_id == book_id
    )
    return db.scalar(stmt.limit(1)) is not None


def _add_weekly_bonus(db: Session, now: datetime.datetime, participation: Participation, on: datetime.date) -> None:
    """LIB-RDP-24: once, when book entries lie in 3 different calendar weeks."""
    db.flush()
    entries = list(db.scalars(sa.select(Entry).where(Entry.participation_id == participation.id)))
    if any(e.source == "bonus" for e in entries):
        return
    weeks = {_week_start(e.on) for e in entries if e.source in BOOK_SOURCES}
    if len(weeks) >= BONUS_WEEKS:
        db.add(
            Entry(
                participation_id=participation.id,
                source="bonus",
                points=POINTS_WEEKLY_BONUS,
                on=on,
                note="",
                created_at=now,
            )
        )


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
    """Create an entry with the featured bonus (LIB-RDP-23), then the weekly bonus (LIB-RDP-24), completion and
    levels."""
    if source in BOOK_SOURCES and book_id is not None and _featured(db, program.id, book_id):
        points += POINTS_FEATURED
    entry = Entry(
        participation_id=participation.id,
        source=source,
        book_id=book_id,
        loan_id=loan_id,
        event_id=event_id,
        points=points,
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


def _eligible_participations(
    db: Session, now: datetime.datetime, member_id: int, branch_id: int
) -> list[tuple[Participation, Program]]:
    """The participations of the member in programs that run today, joined before ``now`` and open to ``branch_id``
    (LIB-RDP-16, LIB-RDP-21)."""
    stmt = (
        sa.select(Participation, Program)
        .join(Program, Program.id == Participation.program_id)
        .where(
            Participation.member_id == member_id,
            Participation.status.in_(COUNTED_STATUSES),
            running_clause(now.date()),
        )
        .order_by(Participation.id)
    )
    return [
        (participation, program)
        for participation, program in db.execute(stmt).all()
        if participation.joined_at <= now and program.branch_id in (None, branch_id)
    ]


def on_loan_returned(db: Session, now: datetime.datetime, actor: User, loan: Loan) -> None:
    """LIB-RDP-16 to LIB-RDP-18, LIB-RDP-41: called when a loan was returned (not when it was lost)."""
    book_id = db.scalar(sa.select(Copy.book_id).where(Copy.id == loan.copy_id))
    if book_id is None:
        return
    late = loan.returned_on is not None and loan.returned_on > loan.due_date
    for participation, program in _eligible_participations(db, now, loan.member_id, loan.branch_id):
        if _has_book(db, participation.id, book_id):
            continue
        add_entry(
            db,
            now,
            actor,
            participation,
            program,
            source="loan",
            points=POINTS_LATE if late else POINTS_ON_TIME,
            on=now.date(),
            book_id=book_id,
            loan_id=loan.id,
        )


def on_event_attended(
    db: Session, now: datetime.datetime, actor: User, member_id: int, event_id: int, branch_id: int
) -> None:
    """LIB-RDP-21."""
    for participation, program in _eligible_participations(db, now, member_id, branch_id):
        exists = sa.select(Entry.id).where(Entry.participation_id == participation.id, Entry.event_id == event_id)
        if db.scalar(exists.limit(1)) is not None:
            continue
        add_entry(
            db, now, actor, participation, program, source="event", points=POINTS_EVENT, on=now.date(),
            event_id=event_id,
        )


# --- manual entries -----------------------------------------------------------------------------


def add_manual(
    db: Session,
    now: datetime.datetime,
    actor: User,
    participation: Participation,
    program: Program,
    book: Book,
    note: str,
) -> Entry:
    """LIB-RDP-19."""
    if participation.status == "left":
        raise participation_not_active(participation)
    today = now.date()
    if not program.is_running(today):
        raise Conflict("The program is not running", code="PROGRAM_NOT_RUNNING", details={"status": program.status})
    if _has_book(db, participation.id, book.id):
        raise Conflict("The book is already counted", code="BOOK_ALREADY_COUNTED", details={"book_id": book.id})
    manual = db.scalar(
        sa.select(sa.func.count())
        .select_from(Entry)
        .where(Entry.participation_id == participation.id, Entry.source == "manual")
    )
    if (manual or 0) >= MANUAL_ENTRY_LIMIT:
        raise Conflict(
            "The participation has too many manual entries",
            code="MANUAL_ENTRY_LIMIT",
            details={"limit": MANUAL_ENTRY_LIMIT},
        )
    entry = add_entry(
        db, now, actor, participation, program, source="manual", points=POINTS_MANUAL, on=today, book_id=book.id,
        note=note,
    )
    db.flush()
    log_entry(
        db, now, actor, "program_entry_added", entry.id, program, participation, book_id=book.id, points=entry.points
    )
    return entry


def remove_manual(db: Session, now: datetime.datetime, actor: User, entry: Entry) -> None:
    """LIB-RDP-20, LIB-RDP-29."""
    participation = db.get(Participation, entry.participation_id)
    assert participation is not None
    program = db.get(Program, participation.program_id)
    assert program is not None
    if entry.source != "manual":
        raise Conflict("Only manual entries can be removed", code="ENTRY_NOT_MANUAL", details={"source": entry.source})
    if participation.status == "left":
        raise participation_not_active(participation)
    entry_id, points, book_id = entry.id, entry.points, entry.book_id
    db.delete(entry)
    recompute(db, participation, program)
    log_entry(db, now, actor, "program_entry_removed", entry_id, program, participation, book_id=book_id, points=points)


# --- reading ------------------------------------------------------------------------------------


def entries_stmt(participation_id: int, source: str | None) -> sa.Select[tuple[Entry]]:
    """LIB-RDP-22."""
    stmt = (
        sa.select(Entry)
        .where(Entry.participation_id == participation_id)
        .order_by(Entry.created_at, Entry.id)
    )
    if source is not None:
        stmt = stmt.where(Entry.source == source)
    return stmt


def book_titles(db: Session, entries: list[Entry]) -> dict[int, str]:
    return lookups.book_titles(db, (e.book_id for e in entries if e.book_id is not None))
