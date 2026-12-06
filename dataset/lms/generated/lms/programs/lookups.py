"""Small lookups shared by the files of module 26.

Imports only models and the audit log, so that ``usage`` can use it without import cycles."""

from __future__ import annotations

import datetime
from collections.abc import Iterable

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.catalog.models import Book
from lms.programs.models import Participation


def book_titles(db: Session, book_ids: Iterable[int]) -> dict[int, str]:
    """``{book id: title}`` for the given ids."""
    ids = set(book_ids)
    if not ids:
        return {}
    rows = db.execute(sa.select(Book.id, Book.title).where(Book.id.in_(ids))).all()
    return {book_id: title for book_id, title in rows}


def count_participations(db: Session, program_id: int, status: str) -> int:
    count = (
        sa.select(sa.func.count())
        .select_from(Participation)
        .where(Participation.program_id == program_id, Participation.status == status)
    )
    return db.scalar(count) or 0


def leave_participation(
    db: Session, now: datetime.datetime, actor_user_id: int | None, participation: Participation, reason: str
) -> None:
    """Mark the participation as ``left`` and write the ``program_left`` audit entry."""
    participation.mark_left(now, reason)
    record(
        db,
        at=now,
        event="program_left",
        actor_user_id=actor_user_id,
        entity_type="program_participation",
        entity_id=participation.id,
        details={
            "program_id": participation.program_id,
            "member_id": participation.member_id,
            "leave_reason": reason,
        },
    )
