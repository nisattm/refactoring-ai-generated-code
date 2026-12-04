"""Small helpers shared by the files of the donations package.

This file imports only models, rules, the core helpers and the audit log, so that ``usage.py`` (which other modules
import) can use it without import cycles. Helpers that need the branch, catalog or notification modules live in
``support.py``.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, TypeVar

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.core.money import format_amount
from lms.core.timeutil import format_datetime
from lms.donations.models import Donation
from lms.donations.rules import STATUS_CANCELLED, local_day_range

if TYPE_CHECKING:
    from lms.branches.models import Branch

OutT = TypeVar("OutT", bound=BaseModel)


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


def cancel_donation(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    donation: Donation,
    reason: str,
    *,
    record_status: bool,
) -> None:
    """Cancel the donation for ``reason`` and write the ``donation_cancelled`` audit entry.

    With ``record_status`` the entry also shows the old and the new status."""
    old = donation.status
    donation.mark_cancelled(reason)
    details: dict[str, Any] = {"cancel_reason": reason}
    if record_status:
        details = {"status": {"old": old, "new": STATUS_CANCELLED}, **details}
    record(
        db,
        at=now,
        event="donation_cancelled",
        actor_user_id=actor_user_id,
        entity_type="donation",
        entity_id=donation.id,
        details=details,
    )


def offered_in_range(first: datetime.date | None, last: datetime.date | None) -> list[sa.ColumnElement[bool]]:
    """The conditions that keep the donations offered on the local days ``first`` to ``last``."""
    start, end = local_day_range(first, last)
    conditions: list[sa.ColumnElement[bool]] = []
    if start is not None:
        conditions.append(Donation.offered_at >= start)
    if end is not None:
        conditions.append(Donation.offered_at < end)
    return conditions


def fmt_dt(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def fmt_date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def fmt_amount(value: Decimal | None) -> str | None:
    return format_amount(value) if value is not None else None


def build_out(model: type[OutT], source: object, **overrides: object) -> OutT:
    """Build the response ``model`` from the attributes of ``source`` with the same names.

    Fields that need another form than the stored one (or do not exist on ``source``) are given as ``overrides``."""
    data: dict[str, object] = {
        name: getattr(source, name) for name in model.model_fields if name not in overrides
    }
    return model.model_validate({**data, **overrides})
