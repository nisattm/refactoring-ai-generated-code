"""Helpers shared by the files of module 26: lookups, audit records, repeated conflicts and the leave step.

Imports only models, errors and the audit log, so that every file of the module (``usage`` included) can use it
without import cycles."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.programs.models import PARTICIPATION_LEFT, Participation, Program

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], ident: int, label: str, resource: str) -> T:
    """The row of ``model`` with the id ``ident``, or ``404`` ``"<label> <id> does not exist"``."""
    row = db.get(model, ident)
    if row is None:
        raise NotFound(f"{label} {ident} does not exist", details={"resource": resource, "id": ident})
    return row


def audit(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Add an audit entry at ``now``."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def invalid_program_status(program: Program) -> Conflict:
    return Conflict(
        "The program status does not allow this", code="INVALID_PROGRAM_STATUS", details={"status": program.status}
    )


def program_ended(program: Program, message: str = "The program has ended") -> Conflict:
    return Conflict(message, code="PROGRAM_ENDED", details={"ends_on": program.ends_on.isoformat()})


def participation_not_active(participation: Participation) -> Conflict:
    return Conflict(
        "The participation is not active",
        code="PARTICIPATION_NOT_ACTIVE",
        details={"status": participation.status},
    )


def mark_left(participation: Participation, now: datetime.datetime, reason: str) -> None:
    """The participation becomes ``left`` at ``now`` for ``reason``."""
    participation.status = PARTICIPATION_LEFT
    participation.left_at = now
    participation.leave_reason = reason
