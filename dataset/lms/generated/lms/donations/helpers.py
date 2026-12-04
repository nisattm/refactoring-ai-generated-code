"""Small helpers shared by the service files of module 22 (errors, notifications, date ranges)."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.clock import LOCAL_TZ
from lms.core.errors import Conflict
from lms.donations.models import Donation, Donor
from lms.notifications.service import notify_donation


def invalid_status(donation: Donation, action: str) -> Conflict:
    return Conflict(
        f"Donation {donation.id} has status {donation.status}: {action} is not allowed",
        code="INVALID_DONATION_STATUS",
        details={"id": donation.id, "status": donation.status},
    )


def inactive_branch(branch: Branch, field: str = "branch_id") -> Conflict:
    return Conflict(
        f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
    )


def notify_donor(
    db: Session, now: datetime.datetime, donor: Donor | None, kind: str, message: str, donation: Donation
) -> None:
    """Notifies the member behind ``donor``; donors without a member are not notified."""
    if donor is None or donor.member_id is None:
        return
    notify_donation(db, now, donor.member_id, kind, message, donation_id=donation.id)


def day_start(day: datetime.date) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time.min, LOCAL_TZ)
