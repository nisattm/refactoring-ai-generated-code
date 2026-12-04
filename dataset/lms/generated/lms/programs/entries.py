"""Entries, completion and rewards: how loans, events and staff add points, when a participation completes, and the
reward and level notifications that follow."""

from __future__ import annotations

import datetime
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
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
from lms.programs import notices, ranking
from lms.programs.common import (
    get_or_404,
    get_participation_or_404,
    get_program_or_404,
    not_active,
    record_event,
)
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

__all__ = [
    "EntryData",
    "Running",
    "add_entry",
    "add_manual",
    "book_titles",
    "entries_stmt",
    "get_entry_or_404",
    "get_participation_or_404",
    "on_event_attended",
    "on_loan_returned",
    "recompute",
    "remove_manual",
    "settle",
]


def get_entry_or_404(db: Session, entry_id: int) -> Entry:
    return get_or_404(db, Entry, entry_id, "Entry", "program_entry")


def _week_start(day: datetime.date) -> datetime.date:
    return day - datetime.timedelta(days=day.weekday())


def _exists(db: Session, stmt: sa.Select[tuple[int]]) -> bool:
    return db.scalar(stmt.limit(1)) is not None


def _entries_of(db: Session, participation_id: int) -> list[Entry]:
    db.flush()
    return list(db.scalars(sa.select(Entry).where(Entry.participation_id == participation_id)))


def recompute(db: Session, participation: Participation, program: Program) -> None:
    """Set ``points``, ``books`` and ``level`` from the entries. The books are the distinct books of the loan and
    manual entries. A completed participation stays at ``bronze`` or above."""
    entries = _entries_of(db, participation.id)
    participation.points = sum(e.points for e in entries)
    participation.books = len({e.book_id for e in entries if e.source in BOOK_SOURCES and e.book_id is not None})
    level = ranking.level_for(participation.books, program.goal_books)
    if participation.completed_at is not None and level == LEVEL_NONE:
        level = LEVEL_BRONZE
    participation.level = level


def _featured(db: Session, program_id: int, book_id: int) -> bool:
    return _exists(
        db, sa.select(ProgramBook.id).where(ProgramBook.program_id == program_id, ProgramBook.book_id == book_id)
    )


def _has_book(db: Session, participation_id: int, book_id: int) -> bool:
    return _exists(
        db,
        sa.select(Entry.id).where(
            Entry.participation_id == participation_id, Entry.source.in_(BOOK_SOURCES), Entry.book_id == book_id
        ),
    )


def _has_event(db: Session, participation_id: int, event_id: int) -> bool:
    return _exists(
        db, sa.select(Entry.id).where(Entry.participation_id == participation_id, Entry.event_id == event_id)
    )


def _count_manual(db: Session, participation_id: int) -> int:
    count = db.scalar(
        sa.select(sa.func.count())
        .select_from(Entry)
        .where(Entry.participation_id == participation_id, Entry.source == SOURCE_MANUAL)
    )
    return count or 0


def _add_weekly_bonus(db: Session, now: datetime.datetime, participation: Participation, on: datetime.date) -> None:
    """Add the weekly bonus, once, when the book entries lie in ``BONUS_WEEKS`` different calendar weeks."""
    db.flush()
    if _exists(
        db, sa.select(Entry.id).where(Entry.participation_id == participation.id, Entry.source == SOURCE_BONUS)
    ):
        return
    days = db.scalars(
        sa.select(Entry.on)
        .where(Entry.participation_id == participation.id, Entry.source.in_(BOOK_SOURCES))
        .distinct()
    )
    if len({_week_start(day) for day in days}) >= BONUS_WEEKS:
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


def _reward(
    db: Session, now: datetime.datetime, actor: User, participation: Participation, program: Program
) -> Decimal:
    """Waive the member's open, unpaid late fees in order, as long as they fit into the rest of the program's
    ``reward_waiver``. Return the waived amount."""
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
    """The member reached the goal: number the completion, give the reward, then audit and notify."""
    last = db.scalar(
        sa.select(sa.func.max(Participation.completion_no)).where(Participation.program_id == program.id)
    )
    participation.status = COMPLETED
    participation.completed_at = now
    participation.completion_no = (last or 0) + 1
    participation.reward_waived = _reward(db, now, actor, participation, program)
    recompute(db, participation, program)
    participation.top_level = participation.level
    record_event(
        db,
        now,
        actor.id,
        "program_completed",
        "program_participation",
        participation.id,
        {
            "program_id": program.id,
            "member_id": participation.member_id,
            "level": participation.level,
            "reward_waived": format_amount(participation.reward_waived),
        },
    )
    text = notices.completed_text(program, participation.books)
    notices.notify(db, now, participation, program, "program_completed", text)


def _notify_new_levels(
    db: Session, now: datetime.datetime, participation: Participation, program: Program
) -> None:
    """Tell the member about each notified level between the highest level reached so far and the current one."""
    old = ranking.level_index(participation.top_level)
    new = ranking.level_index(participation.level)
    for level in LEVELS[old + 1 : new + 1]:
        if level in NOTIFIED_LEVELS:
            text = notices.level_reached_text(program, level)
            notices.notify(db, now, participation, program, "program_level_reached", text)


def settle(db: Session, now: datetime.datetime, actor: User, participation: Participation, program: Program) -> None:
    """Recompute the totals, then complete the participation when the goal is reached, or announce higher levels of a
    completed participation."""
    recompute(db, participation, program)
    if participation.completed_at is None:
        if participation.books >= program.goal_books:
            _complete(db, now, actor, participation, program)
        return
    _notify_new_levels(db, now, participation, program)
    if ranking.level_index(participation.level) > ranking.level_index(participation.top_level):
        participation.top_level = participation.level


@dataclass(frozen=True)
class EntryData:
    """What a new entry records. ``points`` is the base value, before the featured-book bonus."""

    source: str
    points: int
    on: datetime.date
    book_id: int | None = None
    loan_id: int | None = None
    event_id: int | None = None
    note: str = ""


def add_entry(
    db: Session,
    now: datetime.datetime,
    actor: User,
    participation: Participation,
    program: Program,
    data: EntryData,
) -> Entry:
    """Create an entry. A book of the program's featured list gets the featured bonus. A book entry may add the weekly
    bonus. Then the participation is settled (completion and levels)."""
    is_book = data.source in BOOK_SOURCES
    total = data.points
    if is_book and data.book_id is not None and _featured(db, program.id, data.book_id):
        total += POINTS_FEATURED
    entry = Entry(
        participation_id=participation.id,
        source=data.source,
        book_id=data.book_id,
        loan_id=data.loan_id,
        event_id=data.event_id,
        points=total,
        on=data.on,
        note=data.note,
        created_at=now,
    )
    db.add(entry)
    if is_book:
        _add_weekly_bonus(db, now, participation, data.on)
    settle(db, now, actor, participation, program)
    return entry


# --- automatic entries --------------------------------------------------------------------------


class Running(NamedTuple):
    """A participation that counts, with the running program it belongs to."""

    participation: Participation
    program: Program


def _running_participations(db: Session, member_id: int, day: datetime.date) -> list[Running]:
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
    return [Running(*row) for row in db.execute(stmt)]


def _eligible(running: Iterable[Running], now: datetime.datetime, branch_id: int) -> Iterator[Running]:
    """Skip participations that joined after ``now`` and programs that belong to another branch."""
    for item in running:
        if item.participation.joined_at > now:
            continue
        if item.program.branch_id is not None and item.program.branch_id != branch_id:
            continue
        yield item


def on_loan_returned(db: Session, now: datetime.datetime, actor: User, loan: Loan) -> None:
    """Called when a loan was returned (not when it was lost): a book the member has not counted yet in a running
    program earns points; a late return earns fewer."""
    day = now.date()
    book_id = db.scalar(sa.select(Copy.book_id).where(Copy.id == loan.copy_id))
    if book_id is None:
        return
    for participation, program in _eligible(_running_participations(db, loan.member_id, day), now, loan.branch_id):
        if _has_book(db, participation.id, book_id):
            continue
        late = loan.returned_on is not None and loan.returned_on > loan.due_date
        data = EntryData(
            source=SOURCE_LOAN,
            points=POINTS_LATE if late else POINTS_ON_TIME,
            on=day,
            book_id=book_id,
            loan_id=loan.id,
        )
        add_entry(db, now, actor, participation, program, data)


def on_event_attended(
    db: Session, now: datetime.datetime, actor: User, member_id: int, event_id: int, branch_id: int
) -> None:
    """Called when a member attended an event: every running program of the member gets one event entry."""
    day = now.date()
    for participation, program in _eligible(_running_participations(db, member_id, day), now, branch_id):
        if _has_event(db, participation.id, event_id):
            continue
        data = EntryData(source=SOURCE_EVENT, points=POINTS_EVENT, on=day, event_id=event_id)
        add_entry(db, now, actor, participation, program, data)


# --- manual entries -----------------------------------------------------------------------------


def _check_can_add_manual(
    db: Session, participation: Participation, program: Program, book: Book, today: datetime.date
) -> None:
    """The checks of a manual entry, in this order: the participation was left, the program is not running, the book
    is already counted, the limit of manual entries is reached."""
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
    """Staff count a book for a participation by hand."""
    today = now.date()
    _check_can_add_manual(db, participation, program, book, today)
    data = EntryData(source=SOURCE_MANUAL, points=POINTS_MANUAL, on=today, book_id=book.id, note=note)
    entry = add_entry(db, now, actor, participation, program, data)
    db.flush()
    record_event(
        db,
        now,
        actor.id,
        "program_entry_added",
        "program_entry",
        entry.id,
        {
            "program_id": program.id,
            "participation_id": participation.id,
            "member_id": participation.member_id,
            "book_id": book.id,
            "points": entry.points,
        },
    )
    return entry


def remove_manual(db: Session, now: datetime.datetime, actor: User, entry: Entry) -> None:
    """Staff remove a manual entry; the totals and the level of the participation are recomputed. A completed
    participation stays completed."""
    participation = get_participation_or_404(db, entry.participation_id)
    program = get_program_or_404(db, participation.program_id)
    if entry.source != SOURCE_MANUAL:
        raise Conflict("Only manual entries can be removed", code="ENTRY_NOT_MANUAL", details={"source": entry.source})
    if participation.status == LEFT:
        raise not_active(participation)
    entry_id, points, book_id = entry.id, entry.points, entry.book_id
    db.delete(entry)
    recompute(db, participation, program)
    record_event(
        db,
        now,
        actor.id,
        "program_entry_removed",
        "program_entry",
        entry_id,
        {
            "program_id": program.id,
            "participation_id": participation.id,
            "member_id": participation.member_id,
            "book_id": book_id,
            "points": points,
        },
    )


# --- reading ------------------------------------------------------------------------------------


def entries_stmt(participation_id: int, source: str | None) -> sa.Select[tuple[Entry]]:
    """The entries of a participation, oldest first, optionally of one source."""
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
