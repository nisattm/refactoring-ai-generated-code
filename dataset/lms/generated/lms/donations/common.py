"""Small helpers shared by the files of module 22.

Imports only ``core``, ``audit.service`` and ``donations.models`` at module level, so that ``usage`` can use it
without import cycles. The notification service is imported when it is needed (see ``notify_donor``)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.core.money import format_amount
from lms.core.timeutil import format_datetime
from lms.donations.models import Donation, Donor

if TYPE_CHECKING:
    from lms.branches.models import Branch

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], entity_id: int, label: str, resource: str) -> T:
    """The row of ``model`` with the id, or ``NotFound`` ("<label> <id> does not exist")."""
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return entity


def invalid_status(donation: Donation, action: str) -> Conflict:
    return Conflict(
        f"Donation {donation.id} has status {donation.status}: {action} is not allowed",
        code="INVALID_DONATION_STATUS",
        details={"id": donation.id, "status": donation.status},
    )


def branch_inactive(branch: Branch, field: str = "branch_id") -> Conflict:
    return Conflict(
        f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
    )


def audit(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def iso_or_none(date: datetime.date | None) -> str | None:
    return date.isoformat() if date is not None else None


def format_optional(moment: datetime.datetime | None) -> str | None:
    return format_datetime(moment) if moment is not None else None


def amount_or_none(amount: Decimal | None) -> str | None:
    return format_amount(amount) if amount is not None else None


def notify_donor(
    db: Session, now: datetime.datetime, donor: Donor, kind: str, message: str, donation_id: int
) -> None:
    """Notifies the donor when the donor is a member."""
    if donor.member_id is None:
        return
    # Imported here: the notification service must not be loaded when ``usage`` imports this file.
    from lms.notifications.service import notify_donation

    notify_donation(db, now, donor.member_id, kind, message, donation_id=donation_id)
