"""Small helpers shared by the jobs, shipments and reports of the preservation package."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from typing import Any, TypeVar

import sqlalchemy as sa

from lms.core.errors import Conflict, NotFound
from lms.core.timeutil import format_datetime
from lms.purchasing.models import Supplier

_SelectT = TypeVar("_SelectT", bound="sa.Select[Any]")


def not_found(resource: str, label: str, resource_id: int) -> NotFound:
    """The 404 error of a missing ``resource`` (``label`` is the name used in the message)."""
    return NotFound(f"{label} {resource_id} does not exist", details={"resource": resource, "id": resource_id})


def format_optional_date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def format_optional_datetime(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def plain_fields(obj: object, names: Iterable[str]) -> dict[str, Any]:
    """The values of the attributes ``names`` of ``obj``, to be copied unchanged into an output model."""
    return {name: getattr(obj, name) for name in names}


def optional_filters(stmt: _SelectT, pairs: Iterable[tuple[Any, object]]) -> _SelectT:
    """Add ``column == value`` to ``stmt`` for each pair whose value is not ``None``."""
    for column, value in pairs:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


def require_active_supplier(supplier: Supplier | None) -> None:
    """Raise the conflict of an inactive supplier; ``None`` (no supplier) is accepted."""
    if supplier is not None and not supplier.is_active:
        raise Conflict(
            f"Supplier {supplier.id} is inactive",
            code="SUPPLIER_INACTIVE",
            details={"field": "supplier_id", "id": supplier.id},
        )
