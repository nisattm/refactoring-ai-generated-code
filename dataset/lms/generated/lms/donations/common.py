"""Helpers shared by the files of the package.

Imports only the core, the models, the rules and the audit log (the branch model only for type checking), so that
``usage.py`` can use it without import cycles."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.core.money import format_amount
from lms.core.timeutil import format_datetime
from lms.donations.models import Donation
from lms.donations.rules import STATUS_CANCELLED

if TYPE_CHECKING:
    from lms.branches.models import Branch

T = TypeVar("T")
OutT = TypeVar("OutT", bound=BaseModel)


# --- errors -----------------------------------------------------------------------------------


def not_found(resource: str, resource_id: int) -> NotFound:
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


def required(value: T | None, what: str) -> T:
    """``value``, which the stored data guarantees to exist; a missing value is an internal error."""
    if value is None:
        raise RuntimeError(f"Inconsistent donation data: {what} is missing")
    return value


# --- output -----------------------------------------------------------------------------------


def fmt_dt(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def fmt_date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def fmt_amount(value: Decimal | None) -> str | None:
    return format_amount(value) if value is not None else None


class _Overlay:
    """The attributes of ``source``, except those given as ``overrides``."""

    def __init__(self, source: object, overrides: dict[str, Any]) -> None:
        self.__dict__["_source"] = source
        self.__dict__["_overrides"] = overrides

    def __getattr__(self, name: str) -> Any:
        overrides = self.__dict__["_overrides"]
        if name in overrides:
            return overrides[name]
        return getattr(self.__dict__["_source"], name)


def out_model(model: type[OutT], source: object, **overrides: Any) -> OutT:
    """Build ``model`` from the attributes of ``source``; ``overrides`` replace or complete some of them."""
    return model.model_validate(_Overlay(source, overrides), from_attributes=True)


# --- cancellation -----------------------------------------------------------------------------


def cancel_donation(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    donation: Donation,
    reason: str,
    *,
    log_status: bool,
) -> None:
    """Cancel the donation for ``reason`` and write the audit entry.

    ``log_status`` adds the old and the new status to the details of the audit entry."""
    old = donation.status
    donation.mark_cancelled(reason)
    details: dict[str, Any] = {}
    if log_status:
        details["status"] = {"old": old, "new": STATUS_CANCELLED}
    details["cancel_reason"] = reason
    record(
        db,
        at=now,
        event="donation_cancelled",
        actor_user_id=actor_user_id,
        entity_type="donation",
        entity_id=donation.id,
        details=details,
    )

