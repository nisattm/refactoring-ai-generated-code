"""Module-local helpers shared by the files of module 23."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.core.timeutil import format_datetime
from lms.purchasing.models import Supplier

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], id: int, label: str, resource: str) -> T:
    """The row of ``model`` with the primary key ``id``, or a ``NotFound`` error."""
    obj = db.get(model, id)
    if obj is None:
        raise NotFound(f"{label} {id} does not exist", details={"resource": resource, "id": id})
    return obj


def audit(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def iso_or_none(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def format_optional(value: Any | None, formatter: Callable[[Any], str] = format_datetime) -> str | None:
    """``formatter(value)`` (a datetime by default), or ``None`` when there is no value."""
    return formatter(value) if value is not None else None


def supplier_inactive(supplier: Supplier) -> Conflict:
    return Conflict(
        f"Supplier {supplier.id} is inactive",
        code="SUPPLIER_INACTIVE",
        details={"field": "supplier_id", "id": supplier.id},
    )
