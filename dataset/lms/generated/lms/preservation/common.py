"""Small helpers shared by the services of the preservation package."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from typing import Any, TypeVar

import sqlalchemy as sa
from pydantic import BaseModel

from lms.core.errors import Conflict, NotFound
from lms.core.timeutil import format_datetime
from lms.purchasing.models import Supplier

M = TypeVar("M", bound=BaseModel)


def not_found(resource: str, label: str, entity_id: int) -> NotFound:
    """The 404 for a missing ``resource``; ``label`` is the human name used in the message."""
    return NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})


def supplier_inactive(supplier: Supplier) -> Conflict:
    return Conflict(
        f"Supplier {supplier.id} is inactive",
        code="SUPPLIER_INACTIVE",
        details={"field": "supplier_id", "id": supplier.id},
    )


def format_optional_date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def format_optional_datetime(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def optional_filters(stmt: sa.Select[Any], pairs: Iterable[tuple[Any, Any]]) -> sa.Select[Any]:
    """Add ``column == value`` for each ``(column, value)`` pair whose value is not ``None``."""
    for column, value in pairs:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


def build_out(model: type[M], source: object, **overrides: Any) -> M:
    """Create ``model`` from the attributes of ``source`` with the same names; ``overrides`` replace or add fields."""
    values = {name: getattr(source, name) for name in model.model_fields if name not in overrides}
    return model.model_validate({**values, **overrides})
