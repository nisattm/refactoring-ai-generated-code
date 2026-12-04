"""Helpers shared by the interlibrary loan services: lookups, status guards, audit events and counting."""

from __future__ import annotations

import datetime
from typing import Any, Protocol, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.ill.models import IllOutgoing, IllRequest

M = TypeVar("M")


class _HasStatus(Protocol):
    status: str


# --- lookups ----------------------------------------------------------------------


def get_or_404(db: Session, model: type[M], entity_id: int, *, resource: str, label: str) -> M:
    """The addressed row, or ``404 NOT_FOUND`` naming the ``resource``."""
    found = db.get(model, entity_id)
    if found is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return found


def get_reference(db: Session, model: type[M], field: str, value: int) -> M:
    """A row named in a request body: ``404 NOT_FOUND`` when missing (LIB-COM-29)."""
    found = db.get(model, value)
    if found is None:
        raise reference_not_found(field, value)
    return found


def count_rows(db: Session, model: type[Any], *where: Any) -> int:
    """The number of rows of ``model`` that match all the conditions."""
    return db.scalar(sa.select(sa.func.count()).select_from(model).where(*where)) or 0


# --- statuses ---------------------------------------------------------------------


def invalid_status(entity: _HasStatus) -> Conflict:
    return Conflict(
        f"The request has status {entity.status}", code="INVALID_ILL_STATUS", details={"status": entity.status}
    )


def require_status(entity: _HasStatus, *allowed: str) -> None:
    """``409 INVALID_ILL_STATUS`` unless the entity has one of the ``allowed`` statuses."""
    if entity.status not in allowed:
        raise invalid_status(entity)


# --- audit ------------------------------------------------------------------------


def _event_context(entity_type: str, entity: Any) -> dict[str, Any]:
    """The details every event of this kind of entity starts with."""
    if entity_type == "ill_outgoing":
        return {"partner_id": entity.partner_id, "book_id": entity.book_id}
    return {"member_id": entity.member_id}


def record_event(
    db: Session,
    now: datetime.datetime,
    actor_id: int | None,
    entity_type: str,
    entity: IllRequest | IllOutgoing,
    event: str,
    **details: object,
) -> None:
    """Write an audit entry; the details start with the owner of the entity (member, or partner and book)."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_id,
        entity_type=entity_type,
        entity_id=entity.id,
        details={**_event_context(entity_type, entity), **details},
    )


# --- list filters -----------------------------------------------------------------


def apply_equal_filters(stmt: sa.Select[Any], *filters: tuple[Any, Any]) -> sa.Select[Any]:
    """Add ``column == value`` for every ``(column, value)`` pair whose value is not ``None``."""
    for column, value in filters:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


def apply_overdue_filter(stmt: sa.Select[Any], overdue_clause: Any, overdue: bool | None) -> sa.Select[Any]:
    """Keep only the overdue (``True``) or only the not overdue (``False``) rows; ``None`` keeps all."""
    if overdue is None:
        return stmt
    return stmt.where(overdue_clause if overdue else sa.not_(overdue_clause))
