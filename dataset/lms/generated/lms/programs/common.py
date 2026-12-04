"""Helpers shared by the files of the package: lookups, audit records and the "not active" error.

Imports only the core errors and the audit log, so that every file of the package (also ``usage.py``) can use it."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.programs.models import Participation, Program

_Row = TypeVar("_Row")


def get_or_404(db: Session, model: type[_Row], entity_id: int, label: str, resource: str) -> _Row:
    """The row ``entity_id`` of ``model``, or ``404``; ``label`` starts the message and ``resource`` names the entity
    in the error details."""
    row = db.get(model, entity_id)
    if row is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return row


def get_program_or_404(db: Session, program_id: int) -> Program:
    return get_or_404(db, Program, program_id, "Program", "program")


def get_participation_or_404(db: Session, participation_id: int) -> Participation:
    return get_or_404(db, Participation, participation_id, "Participation", "participation")


def record_event(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Write one audit entry of the programs."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def not_active(participation: Participation) -> Conflict:
    """The error for an action that needs an active participation."""
    return Conflict(
        "The participation is not active",
        code="PARTICIPATION_NOT_ACTIVE",
        details={"status": participation.status},
    )
