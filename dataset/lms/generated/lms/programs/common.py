"""Small helpers shared by the files of the reading programs: lookups, audit events and common errors.

This file is imported by ``usage.py``, so it imports only the audit log, the core errors and the models."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.programs.models import Participation

T = TypeVar("T")


def not_found(message: str, resource: str, **details: Any) -> NotFound:
    """A ``NotFound`` whose ``details`` name the missing ``resource``."""
    return NotFound(message, details={"resource": resource, **details})


def get_or_404(db: Session, model: type[T], object_id: int, *, resource: str, label: str) -> T:
    """The row of ``model`` with the given id, or a ``NotFound`` that says ``"<label> <id> does not exist"``."""
    row = db.get(model, object_id)
    if row is None:
        raise not_found(f"{label} {object_id} does not exist", resource, id=object_id)
    return row


def exists(db: Session, stmt: sa.Select[Any]) -> bool:
    """Whether ``stmt`` returns at least one row."""
    return db.scalar(stmt.limit(1)) is not None


def not_active(participation: Participation) -> Conflict:
    """The error for an action on a participation that is not ``active``."""
    return Conflict(
        "The participation is not active",
        code="PARTICIPATION_NOT_ACTIVE",
        details={"status": participation.status},
    )


def record_event(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Write one audit record."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )
