"""Programs: create, change, publish, cancel, copy, featured books and reading."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.core.errors import Conflict, ValidationFailed
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.programs import notices
from lms.programs.common import get_program_or_404 as get_program_or_404
from lms.programs.common import record_event
from lms.programs.models import (
    ACTIVE,
    CANCELLED,
    CLOSED,
    COMPLETED,
    COUNTED_STATUSES,
    DRAFT,
    LEAVE_PROGRAM_CANCELLED,
    OPEN_STATUSES,
    PUBLIC_STATUSES,
    PUBLISHED,
    Participation,
    Program,
    ProgramBook,
)
from lms.programs.rules import MAX_DAYS, MIN_DAYS
from lms.programs.schemas import ProgramOut, program_out

PUBLISHED_FIELDS = ("description", "ends_on", "max_participants")


def _status_error(program: Program) -> Conflict:
    return Conflict(
        "The program status does not allow this", code="INVALID_PROGRAM_STATUS", details={"status": program.status}
    )


# --- figures ------------------------------------------------------------------------------------


class Counts(NamedTuple):
    """The figures of a program: the counted participations, and the completed ones among them."""

    participants: int
    completed: int


def counts(db: Session, program_id: int) -> Counts:
    """``active`` and ``completed`` participations (the participants), and the completed ones."""
    rows = db.execute(
        sa.select(Participation.status, sa.func.count())
        .where(Participation.program_id == program_id, Participation.status.in_(COUNTED_STATUSES))
        .group_by(Participation.status)
    ).all()
    by_status = {status: n for status, n in rows}
    completed = by_status.get(COMPLETED, 0)
    return Counts(by_status.get(ACTIVE, 0) + completed, completed)


def to_out(db: Session, program: Program) -> ProgramOut:
    participants, completed = counts(db, program.id)
    return program_out(program, participants=participants, completed=completed)


# --- validation ---------------------------------------------------------------------------------


def check_span(starts_on: datetime.date, ends_on: datetime.date) -> None:
    """``ends_on`` - ``starts_on`` is ``MIN_DAYS`` to ``MAX_DAYS`` days."""
    days = (ends_on - starts_on).days
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise ValidationFailed.single("ends_on", f"ends_on must be {MIN_DAYS} to {MAX_DAYS} days after starts_on")


def check_branch(db: Session, branch_id: int | None) -> Branch | None:
    """An unknown branch is ``422`` on the field, an inactive one ``409 BRANCH_INACTIVE``.

    ``lms.branches.service.require_active_branch`` is not used: it answers an unknown branch with ``404``, and the
    programs answer ``422``."""
    if branch_id is None:
        return None
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise ValidationFailed.single("branch_id", f"branch {branch_id} does not exist")
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": "branch_id", "id": branch_id}
        )
    return branch


def _name_taken(db: Session, name: str, except_id: int | None = None) -> bool:
    """Whether a program that is not ``cancelled`` has this name (compared by the normalized name)."""
    stmt = sa.select(Program.id).where(Program.name_key == normalize(name), Program.status != CANCELLED)
    if except_id is not None:
        stmt = stmt.where(Program.id != except_id)
    return db.scalar(stmt.limit(1)) is not None


def check_name_free(db: Session, name: str, *, except_id: int | None = None) -> None:
    if _name_taken(db, name, except_id):
        raise Conflict("A program with this name exists", code="CONFLICT", details={"field": "name"})


# --- create and change --------------------------------------------------------------------------


def _created(db: Session, now: datetime.datetime, actor: User, program: Program, **extra: Any) -> None:
    record_event(
        db,
        now,
        actor.id,
        "program_created",
        "program",
        program.id,
        {
            "name": program.name,
            "branch_id": program.branch_id,
            "starts_on": program.starts_on.isoformat(),
            "ends_on": program.ends_on.isoformat(),
            "goal_books": program.goal_books,
            **extra,
        },
    )


def create_program(db: Session, now: datetime.datetime, actor: User, data: dict[str, Any]) -> Program:
    """Create a ``draft`` program; the span, the branch and the name are checked in this order."""
    check_span(data["starts_on"], data["ends_on"])
    check_branch(db, data["branch_id"])
    check_name_free(db, data["name"])
    program = Program(**data, name_key=normalize(data["name"]), status=DRAFT, created_at=now)
    db.add(program)
    db.flush()
    _created(db, now, actor, program)
    return program


def _check_published_change(db: Session, program: Program, fields: dict[str, Any], today: datetime.date) -> None:
    """A published program only changes ``PUBLISHED_FIELDS``; ``ends_on`` may not move earlier and
    ``max_participants`` may not fall below the participants. Checked in this order."""
    locked = [name for name in fields if name not in PUBLISHED_FIELDS]
    if locked:
        raise Conflict(
            "Only description, ends_on and max_participants can change on a published program",
            code="PROGRAM_PUBLISHED",
            details={"fields": locked},
        )
    ends_on = fields.get("ends_on")
    if ends_on is not None and (ends_on < today or ends_on < program.ends_on):
        raise ValidationFailed.single("ends_on", "ends_on must not be earlier than today or the current ends_on")
    limit = fields.get("max_participants")
    if limit is not None:
        participants, _ = counts(db, program.id)
        if limit < participants:
            raise Conflict(
                "max_participants is below the number of participants",
                code="PARTICIPANTS_ABOVE_LIMIT",
                details={"participants": participants},
            )


def _apply(program: Program, fields: dict[str, Any]) -> None:
    for name, value in fields.items():
        setattr(program, name, value)
    if "name" in fields:
        program.name_key = normalize(fields["name"])


def update_program(
    db: Session, now: datetime.datetime, actor: User, program: Program, fields: dict[str, Any]
) -> Program:
    """Change a ``draft`` or ``published`` program. The checks run in this order: status, the published rules,
    span, branch, name."""
    if program.status in (CLOSED, CANCELLED):
        raise _status_error(program)
    if program.status == PUBLISHED:
        _check_published_change(db, program, fields, now.date())
    check_span(fields.get("starts_on", program.starts_on), fields.get("ends_on", program.ends_on))
    if "branch_id" in fields and fields["branch_id"] != program.branch_id:
        check_branch(db, fields["branch_id"])
    if "name" in fields:
        check_name_free(db, fields["name"], except_id=program.id)

    diff = changes({name: getattr(program, name) for name in fields}, fields)
    _apply(program, fields)
    if diff:
        details = {name: _jsonable(change) for name, change in diff.items()}
        record_event(db, now, actor.id, "program_updated", "program", program.id, details)
    return program


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format_amount(value)
    return value


def _jsonable(change: dict[str, Any]) -> dict[str, Any]:
    return {"old": _json_value(change["old"]), "new": _json_value(change["new"])}


# --- publish and cancel -------------------------------------------------------------------------


def publish(db: Session, now: datetime.datetime, actor: User, program: Program) -> Program:
    """A ``draft`` program that has not ended becomes ``published``."""
    if program.status != DRAFT:
        raise _status_error(program)
    if program.ends_on < now.date():
        raise Conflict(
            "The program has already ended", code="PROGRAM_ENDED", details={"ends_on": program.ends_on.isoformat()}
        )
    program.status = PUBLISHED
    program.published_at = now
    record_event(
        db,
        now,
        actor.id,
        "program_published",
        "program",
        program.id,
        {"starts_on": program.starts_on.isoformat(), "ends_on": program.ends_on.isoformat()},
    )
    return program


def _leave_all(db: Session, now: datetime.datetime, program: Program) -> int:
    """The active participations leave a cancelled program; each member is notified. Return how many left."""
    active = db.scalars(
        sa.select(Participation)
        .where(Participation.program_id == program.id, Participation.status == ACTIVE)
        .order_by(Participation.id)
    ).all()
    for participation in active:
        participation.mark_left(now, LEAVE_PROGRAM_CANCELLED)
        notices.notify(db, now, participation, program, "program_cancelled", notices.cancelled_text(program))
    return len(active)


def cancel(db: Session, now: datetime.datetime, actor: User, program: Program) -> Program:
    """A ``draft`` or ``published`` program is cancelled and its active participations end."""
    if program.status not in OPEN_STATUSES:
        raise _status_error(program)
    program.status = CANCELLED
    left = _leave_all(db, now, program)
    record_event(db, now, actor.id, "program_cancelled", "program", program.id, {"participants_left": left})
    return program


# --- featured books -----------------------------------------------------------------------------


class FeaturedBook(NamedTuple):
    book_id: int
    title: str


def featured_books(db: Session, program_id: int) -> list[FeaturedBook]:
    """The featured books ordered by title (normalized), then id."""
    rows = db.execute(
        sa.select(Book.id, Book.title)
        .join(ProgramBook, ProgramBook.book_id == Book.id)
        .where(ProgramBook.program_id == program_id)
    ).all()
    books = [FeaturedBook(book_id, title) for book_id, title in rows]
    return sorted(books, key=lambda book: (normalize(book.title), book.book_id))


def _check_book_ids(db: Session, book_ids: list[int]) -> None:
    """The ids must be distinct and name existing books; all problems are reported together."""
    problems = []
    if len(set(book_ids)) != len(book_ids):
        problems.append({"field": "book_ids", "problem": "book_ids must be distinct"})
    known = set(db.scalars(sa.select(Book.id).where(Book.id.in_(book_ids)))) if book_ids else set()
    for index, book_id in enumerate(book_ids):
        if book_id not in known:
            problems.append({"field": f"book_ids.{index}", "problem": f"book {book_id} does not exist"})
    if problems:
        raise ValidationFailed(problems)


def set_books(
    db: Session, now: datetime.datetime, actor: User, program: Program, book_ids: list[int]
) -> list[FeaturedBook]:
    """Replace the featured books. The book ids are checked (422) before the program status (409)."""
    _check_book_ids(db, book_ids)
    if program.status not in OPEN_STATUSES:
        raise _status_error(program)
    db.execute(sa.delete(ProgramBook).where(ProgramBook.program_id == program.id))
    for book_id in book_ids:
        db.add(ProgramBook(program_id=program.id, book_id=book_id))
    db.flush()
    record_event(db, now, actor.id, "program_books_set", "program", program.id, {"book_ids": sorted(book_ids)})
    return featured_books(db, program.id)


# --- copy ---------------------------------------------------------------------------------------


def book_ids_stmt(program_id: int) -> sa.Select[tuple[int]]:
    """The ids of the featured books of a program, in id order."""
    return sa.select(ProgramBook.book_id).where(ProgramBook.program_id == program_id).order_by(ProgramBook.book_id)


#: The old name of ``book_ids_stmt``.
select_books = book_ids_stmt


def _copy_name(db: Session, name: str) -> str:
    candidate = f"{name} (copy)"
    n = 1
    while _name_taken(db, candidate):
        n += 1
        candidate = f"{name} (copy {n})"
    return candidate


def _copy_fields(source: Program) -> dict[str, Any]:
    """The fields a copy takes over from ``source``; the name and the dates are set by the caller."""
    return {
        "description": source.description,
        "branch_id": source.branch_id,
        "audience": source.audience,
        "goal_books": source.goal_books,
        "max_participants": source.max_participants,
        "reward_waiver": source.reward_waiver,
    }


def copy_program(
    db: Session, now: datetime.datetime, actor: User, source: Program, starts_on: datetime.date
) -> Program:
    """A ``draft`` copy of ``source`` that starts on ``starts_on``, has the same length, and the same featured books."""
    name = _copy_name(db, source.name)
    program = Program(
        **_copy_fields(source),
        name=name,
        name_key=normalize(name),
        starts_on=starts_on,
        ends_on=starts_on + (source.ends_on - source.starts_on),
        status=DRAFT,
        created_at=now,
    )
    db.add(program)
    db.flush()
    for book_id in db.scalars(book_ids_stmt(source.id)):
        db.add(ProgramBook(program_id=program.id, book_id=book_id))
    db.flush()
    _created(db, now, actor, program, copied_from=source.id)
    return program


# --- reading ------------------------------------------------------------------------------------


def programs_stmt(
    *,
    statuses: tuple[str, ...] | None,
    status: str | None,
    branch_id: int | None,
    running: bool | None,
    today: datetime.date,
) -> sa.Select[tuple[Program]]:
    """The programs ordered by start date. ``statuses`` limits the programs that may be seen (``None``: all), the
    other arguments are the filters of the request."""
    stmt = sa.select(Program).order_by(Program.starts_on, Program.id)
    if statuses is not None:
        stmt = stmt.where(Program.status.in_(statuses))
    if status is not None:
        stmt = stmt.where(Program.status == status)
    if branch_id is not None:
        stmt = stmt.where(Program.branch_id == branch_id)
    if running is not None:
        is_running = Program.running_clause(today)
        stmt = stmt.where(is_running if running else sa.not_(is_running))
    return stmt


def list_stmt(
    *, status: str | None, branch_id: int | None, running: bool | None, today: datetime.date, member_view: bool
) -> sa.Select[tuple[Program]]:
    """``programs_stmt`` for the API: members only see ``published`` and ``closed`` programs."""
    return programs_stmt(
        statuses=PUBLIC_STATUSES if member_view else None,
        status=status,
        branch_id=branch_id,
        running=running,
        today=today,
    )
