"""Helpers shared by the incoming and the outgoing request services."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.errors import Conflict, reference_not_found


def iso_or_none(day: datetime.date | None) -> str | None:
    return day.isoformat() if day is not None else None


def invalid_status(status: str) -> Conflict:
    """``409 INVALID_ILL_STATUS``: the action is not allowed in the current status of the request."""
    return Conflict(f"The request has status {status}", code="INVALID_ILL_STATUS", details={"status": status})


def require_branch_exists(db: Session, field: str, branch_id: int) -> None:
    """A branch referenced from a request body: ``404 NOT_FOUND`` if missing (LIB-COM-29).

    Called before the status check of the request; the active check follows it (``require_active_branch``).
    """
    if db.get(Branch, branch_id) is None:
        raise reference_not_found(field, branch_id)
