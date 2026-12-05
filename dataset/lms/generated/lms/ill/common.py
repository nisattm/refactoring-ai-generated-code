"""Helpers shared by the services and schemas of module 18."""

from __future__ import annotations

import datetime
from typing import Protocol

from lms.core.errors import Conflict


class _HasStatus(Protocol):
    status: str


def invalid_status(entity: _HasStatus) -> Conflict:
    """``409 INVALID_ILL_STATUS`` for an action the current status of a request does not allow."""
    return Conflict(
        f"The request has status {entity.status}", code="INVALID_ILL_STATUS", details={"status": entity.status}
    )


def iso_or_none(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None
