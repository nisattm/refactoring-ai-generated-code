"""Small helpers shared by the files of module 11."""

from __future__ import annotations

import datetime
from typing import TypeVar

from sqlalchemy.orm import Session

from lms.core.errors import NotFound

_T = TypeVar("_T")


def not_found(resource: str, entity_id: int) -> NotFound:
    """The ``404 NOT_FOUND`` error for a resource addressed by its id in the path."""
    return NotFound(
        f"{resource.capitalize()} {entity_id} does not exist", details={"resource": resource, "id": entity_id}
    )


def get_or_404(db: Session, model: type[_T], resource: str, entity_id: int) -> _T:
    entity = db.get(model, entity_id)
    if entity is None:
        raise not_found(resource, entity_id)
    return entity


def format_optional_date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None
