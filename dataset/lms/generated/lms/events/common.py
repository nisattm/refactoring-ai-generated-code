"""Helpers shared by the services of module 20 (errors, lookups, audit entries).

This module imports only ``lms.core.errors`` and ``lms.audit.service``."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound, reference_not_found

T = TypeVar("T")


def error(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` with the module's specific error ``code``."""
    return Conflict(message, code=code, details=details)


def get_or_404(db: Session, model: type[T], entity_id: int, *, label: str, resource: str) -> T:
    """The entity with the id, or ``404 NOT_FOUND`` for the addressed resource."""
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return entity


def require_ref(db: Session, model: type[T], field: str, value: int) -> T:
    """The referenced entity, or ``404 NOT_FOUND`` for an id of a request field (LIB-COM-29)."""
    entity = db.get(model, value)
    if entity is None:
        raise reference_not_found(field, value)
    return entity


def audit(
    db: Session,
    now: datetime.datetime,
    actor_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any] | None,
) -> None:
    """Add an audit entry of ``event`` at ``now`` to the transaction."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )
