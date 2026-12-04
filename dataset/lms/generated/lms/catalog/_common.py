"""Helpers shared by the catalog services."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import InstrumentedAttribute, Session

from lms.audit.service import record
from lms.auth.models import User
from lms.core.errors import Conflict, NotFound

T = TypeVar("T")


def not_found(resource: str, resource_id: int) -> NotFound:
    return NotFound(
        f"{resource.capitalize()} {resource_id} does not exist", details={"resource": resource, "id": resource_id}
    )


def get_or_404(db: Session, model: type[T], resource: str, resource_id: int) -> T:
    entity = db.get(model, resource_id)
    if entity is None:
        raise not_found(resource, resource_id)
    return entity


def exists(db: Session, stmt: sa.Select[Any]) -> bool:
    """True if the single-column ``stmt`` returns at least one row."""
    return db.scalar(stmt.limit(1)) is not None


def require_unique(
    db: Session,
    id_column: InstrumentedAttribute[int],
    key_column: InstrumentedAttribute[Any],
    value: Any,
    *,
    message: str,
    field: str,
    own_id: int | None = None,
) -> None:
    """``409 CONFLICT`` if another row (not ``own_id``) already has ``value`` in ``key_column``."""
    stmt = sa.select(id_column).where(key_column == value)
    if own_id is not None:
        stmt = stmt.where(id_column != own_id)
    if db.scalar(stmt) is not None:
        raise Conflict(message, details={"field": field})


def in_use(message: str, entity_id: int) -> Conflict:
    return Conflict(message, code="IN_USE", details={"id": entity_id})


def audit(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    entity_type: str,
    entity_id: int,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )
