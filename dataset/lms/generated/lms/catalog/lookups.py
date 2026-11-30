"""Shared lookup helpers of the catalog: 404 on missing rows and uniqueness checks."""

from __future__ import annotations

from typing import Any, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import InstrumentedAttribute, Session

from lms.core.errors import NotFound

T = TypeVar("T")


def resource_not_found(resource: str, resource_id: int) -> NotFound:
    return NotFound(
        f"{resource.capitalize()} {resource_id} does not exist", details={"resource": resource, "id": resource_id}
    )


def get_or_404(db: Session, model: type[T], resource: str, resource_id: int) -> T:
    row = db.get(model, resource_id)
    if row is None:
        raise resource_not_found(resource, resource_id)
    return row


def is_taken(
    db: Session,
    id_column: InstrumentedAttribute[int],
    key_column: InstrumentedAttribute[Any],
    value: Any,
    *,
    own_id: int | None = None,
) -> bool:
    """True if a row other than ``own_id`` already has ``value`` in ``key_column``."""
    stmt = sa.select(id_column).where(key_column == value)
    if own_id is not None:
        stmt = stmt.where(id_column != own_id)
    return db.scalar(stmt) is not None


def has_rows(db: Session, id_column: InstrumentedAttribute[Any], *conditions: Any) -> bool:
    """True if at least one row matches all ``conditions``."""
    return db.scalar(sa.select(id_column).where(*conditions).limit(1)) is not None
