"""Helpers shared by the incoming, outgoing and partner services."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from typing import Any, Protocol, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound

T = TypeVar("T")

# The fields of an entity that every audit event of that entity carries.
_EVENT_CONTEXT: dict[str, tuple[str, ...]] = {
    "ill_request": ("member_id",),
    "ill_outgoing": ("partner_id", "book_id"),
}


class _HasStatus(Protocol):
    status: str


class InconsistentDataError(RuntimeError):
    """Stored data breaks an invariant of the interlibrary workflow (a bug, not a client error)."""


def require_present(value: T | None, what: str) -> T:
    """``value`` itself; an internal error when it is missing although the workflow guarantees it."""
    if value is None:
        raise InconsistentDataError(f"Inconsistent interlibrary loan data: {what} is missing")
    return value


def invalid_status(entity: _HasStatus) -> Conflict:
    return Conflict(
        f"The request has status {entity.status}", code="INVALID_ILL_STATUS", details={"status": entity.status}
    )


def require_status(entity: _HasStatus, *allowed: str) -> None:
    """``409 INVALID_ILL_STATUS`` unless the entity has one of the ``allowed`` statuses."""
    if entity.status not in allowed:
        raise invalid_status(entity)


def not_found(resource: str, label: str, entity_id: int) -> NotFound:
    return NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})


def record_event(
    db: Session,
    now: datetime.datetime,
    actor_id: int | None,
    entity_type: str,
    entity: Any,
    event: str,
    **details: object,
) -> None:
    """Audit an event of an ``ill_request`` or ``ill_outgoing`` entity, with the entity's context fields."""
    context = {name: getattr(entity, name) for name in _EVENT_CONTEXT[entity_type]}
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_id,
        entity_type=entity_type,
        entity_id=entity.id,
        details={**context, **details},
    )


def count_rows(db: Session, model: type, *where: sa.ColumnElement[bool]) -> int:
    """The number of ``model`` rows matching all of the ``where`` conditions."""
    return db.scalar(sa.select(sa.func.count()).select_from(model).where(*where)) or 0


def apply_filters(
    stmt: sa.Select[Any],
    equal: Iterable[tuple[Any, object | None]],
    overdue_clause: sa.ColumnElement[bool],
    overdue: bool | None,
) -> sa.Select[Any]:
    """Filter a list query: each ``(column, value)`` pair whose value is set, then the overdue flag."""
    for column, value in equal:
        if value is not None:
            stmt = stmt.where(column == value)
    if overdue is not None:
        stmt = stmt.where(overdue_clause if overdue else sa.not_(overdue_clause))
    return stmt
