"""Import of a JSON dataset (LIB-IO-01 to LIB-IO-06, LIB-IO-10, LIB-IO-11, LIB-IF-11)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.import_validation import MAX_PROBLEMS, Problems, check_consistency, field_path, parse_dataset
from lms.audit.import_writer import UNUSABLE_PASSWORD_HASH, write_dataset
from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.core.errors import Conflict, ValidationFailed
from lms.core.text import normalize
from lms.members.models import Member

__all__ = ["MAX_PROBLEMS", "UNUSABLE_PASSWORD_HASH", "import_data"]


def _is_empty(db: Session) -> bool:
    return all(db.scalar(sa.select(model.id).limit(1)) is None for model in (Branch, Book, Member))


def _check_against_users(db: Session, parsed: dict[str, list[Any]], problems: Problems) -> None:
    """LIB-IO-05: no member may take the e-mail address of an existing user."""
    taken = set(db.scalars(sa.select(User.email_key)))
    for index, member in enumerate(parsed["members"]):
        if normalize(member.email) in taken:
            problems.add(field_path("members", index, "email"), "a user with this e-mail address already exists")


def _creator_id(db: Session, actor_user_id: int | None) -> int:
    """The actor, or the first administrator for an import without an actor."""
    if actor_user_id is not None:
        return actor_user_id
    admin_id = db.scalar(sa.select(User.id).where(User.role == "admin").order_by(User.id).limit(1))
    assert admin_id is not None
    return admin_id


def import_data(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    holidays: Container[datetime.date],
    data: Any,
) -> dict[str, int]:
    """Import ``data`` into the transaction of ``db``; returns the counts (LIB-IO-01).

    Raises ``ValidationFailed`` (LIB-IO-03) or ``Conflict`` with code ``DATABASE_NOT_EMPTY`` (LIB-IO-02).
    Check order: layout and records (422), then an empty database (409), then checks against stored users (422).
    """
    problems = Problems()
    parsed = parse_dataset(data, problems)
    check_consistency(parsed, data, now.date(), problems)
    if problems:
        raise ValidationFailed(problems.items)
    if not _is_empty(db):
        raise Conflict(
            "Import is allowed only when the database has no branch, book or member", code="DATABASE_NOT_EMPTY"
        )

    _check_against_users(db, parsed, problems)
    if problems:
        raise ValidationFailed(problems.items)

    counts = write_dataset(db, now, _creator_id(db, actor_user_id), holidays, parsed)
    record(
        db,
        at=now,
        event="data_imported",
        actor_user_id=actor_user_id,
        entity_type="dataset",
        entity_id=None,
        details=dict(counts),
    )
    return counts
