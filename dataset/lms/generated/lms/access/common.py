"""Helpers shared by the files of module 28.

Imports only models, errors and the audit log, so that every file of the module can use it."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import NotFound


def get_or_404[T](db: Session, model: type[T], ident: int, label: str, resource: str) -> T:
    """The row of ``model`` with this id, or ``404 NOT_FOUND`` with the message "<label> <id> does not exist"."""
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
    details: dict[str, Any] | None,
) -> None:
    """Add an audit entry for an event of this module at ``now``."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )
