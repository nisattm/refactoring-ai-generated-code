"""Small helpers shared by the services of the preservation module."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa

from lms.core.errors import Conflict, NotFound
from lms.core.timeutil import format_datetime
from lms.purchasing.models import Supplier


def not_found(resource: str, label: str, resource_id: int) -> NotFound:
    """The 404 for a missing ``resource`` (``label`` is the name used in the message)."""
    return NotFound(f"{label} {resource_id} does not exist", details={"resource": resource, "id": resource_id})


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


def attributes(obj: object, names: Iterable[str]) -> dict[str, Any]:
    """The attributes ``names`` of ``obj`` as a dict, for fields that are copied unchanged into a response."""
    return {name: getattr(obj, name) for name in names}


def optional_filters(stmt: sa.Select[Any], pairs: Iterable[tuple[Any, Any]]) -> sa.Select[Any]:
    """Add ``column == value`` to ``stmt`` for each ``(column, value)`` pair whose value is not ``None``."""
    for column, value in pairs:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt
