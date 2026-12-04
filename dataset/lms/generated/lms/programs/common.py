"""Helpers shared by the files of the package: row lookup, audit events and the not-active error.

Imports only the audit log and the core errors, so that every file of the package (including ``usage``)
can use it."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.programs.models import Participation


def get_or_404(db: Session, model: type[Any], object_id: int, *, resource: str, label: str) -> Any:
    """The row of ``model`` with this id, or ``NotFound`` (``"<label> <id> does not exist"``)."""
    row = db.get(model, object_id)
    if row is None:
        raise NotFound(f"{label} {object_id} does not exist", details={"resource": resource, "id": object_id})
    return row


def log_event(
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


def not_active(participation: Participation) -> Conflict:
    """The error for an action that needs an active participation."""
    return Conflict(
        "The participation is not active",
        code="PARTICIPATION_NOT_ACTIVE",
        details={"status": participation.status},
    )
