"""Helpers shared by the catalog services: lookups, existence and uniqueness checks, audit entries."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import InstrumentedAttribute, Session

from lms.audit.service import record
from lms.auth.models import User
from lms.core.errors import Conflict, NotFound, reference_not_found


def get_or_404[T](db: Session, model: type[T], resource: str, resource_id: int) -> T:
    entity = db.get(model, resource_id)
    if entity is None:
        raise NotFound(
            f"{resource.capitalize()} {resource_id} does not exist", details={"resource": resource, "id": resource_id}
        )
    return entity


def require_reference(db: Session, model: type[Any], field: str, entity_id: int) -> None:
    """A reference from a request body: ``404 NOT_FOUND`` with the field name (LIB-COM-29)."""
    if db.get(model, entity_id) is None:
        raise reference_not_found(field, entity_id)


def exists(db: Session, stmt: sa.Select[Any]) -> bool:
    return db.scalar(stmt.limit(1)) is not None


def ensure_unique(
    db: Session,
    id_column: InstrumentedAttribute[int],
    key_column: InstrumentedAttribute[Any],
    key: Any,
    *,
    field: str,
    message: str,
    own_id: int | None = None,
) -> None:
    """``409 CONFLICT`` if another row (not ``own_id``) already has ``key`` in ``key_column``."""
    stmt = sa.select(id_column).where(key_column == key)
    if own_id is not None:
        stmt = stmt.where(id_column != own_id)
    if exists(db, stmt):
        raise Conflict(message, details={"field": field})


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
