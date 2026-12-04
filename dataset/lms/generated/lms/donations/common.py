"""Helpers shared by the services of the donations package: not-found and conflict errors, optional value
formatting, lookups of rows that must exist, the audit entry of a donation and the offered-date window.

Imports only models, rules and the audit log, so that ``usage.py``, which other modules import, can use it
without import cycles."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any, TypeVar

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound
from lms.core.money import format_amount
from lms.core.timeutil import format_datetime
from lms.donations.models import Donation, Donor
from lms.donations.rules import local_day_range

T = TypeVar("T")


# --- errors -----------------------------------------------------------------------------------


def not_found(resource: str, resource_id: int) -> NotFound:
    """``404 NOT_FOUND`` for a donor, a donation or another resource addressed by its id."""
    return NotFound(
        f"{resource.capitalize()} {resource_id} does not exist", details={"resource": resource, "id": resource_id}
    )


def invalid_status(donation: Donation, action: str) -> Conflict:
    return Conflict(
        f"Donation {donation.id} has status {donation.status}: {action} is not allowed",
        code="INVALID_DONATION_STATUS",
        details={"id": donation.id, "status": donation.status},
    )


def inactive_branch(branch: Branch, field: str) -> Conflict:
    return Conflict(
        f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
    )


# --- rows that must exist ---------------------------------------------------------------------


def required(row: T | None, what: str) -> T:
    """The row of a stored reference. A missing row is a broken database, not a client error."""
    if row is None:
        raise LookupError(f"{what} is referenced but does not exist")
    return row


def get_branch(db: Session, branch_id: int) -> Branch:
    return required(db.get(Branch, branch_id), f"branch {branch_id}")


def get_donor(db: Session, donor_id: int) -> Donor:
    return required(db.get(Donor, donor_id), f"donor {donor_id}")


# --- output -----------------------------------------------------------------------------------


def fmt_dt(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def fmt_date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def fmt_amount(value: Decimal | None) -> str | None:
    return format_amount(value) if value is not None else None


def copy_fields(model: type[BaseModel], source: object, *computed: str) -> dict[str, Any]:
    """The attributes of ``source`` that have the name of a field of ``model``, except the ``computed`` fields."""
    return {name: getattr(source, name) for name in model.model_fields if name not in computed}


# --- audit ------------------------------------------------------------------------------------


def donation_event(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    donation: Donation,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="donation",
        entity_id=donation.id,
        details=details,
    )


def record_cancellation(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    donation: Donation,
    *,
    old_status: str | None = None,
) -> None:
    """Audit a cancelled donation; the old status is part of the entry when the caller knows it."""
    details: dict[str, Any] = {}
    if old_status is not None:
        details["status"] = {"old": old_status, "new": donation.status}
    details["cancel_reason"] = donation.cancel_reason
    donation_event(db, now, actor_user_id, "donation_cancelled", donation, details)


# --- queries ----------------------------------------------------------------------------------


def within_offered_range(
    stmt: sa.Select[Any], first: datetime.date | None, last: datetime.date | None
) -> sa.Select[Any]:
    """Keep the donations offered on the local days ``first`` to ``last`` (both included, either may be missing)."""
    start, end = local_day_range(first, last)
    if start is not None:
        stmt = stmt.where(Donation.offered_at >= start)
    if end is not None:
        stmt = stmt.where(Donation.offered_at < end)
    return stmt
