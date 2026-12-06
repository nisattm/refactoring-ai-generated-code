"""Business-rule errors shared by the donation services."""

from __future__ import annotations

from lms.branches.models import Branch
from lms.core.errors import Conflict
from lms.donations.models import Donation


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
