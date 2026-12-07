"""Copy statuses and allowed transitions (section 8.2)."""

from __future__ import annotations

from typing import Literal

from lms.catalog.models import Copy
from lms.core.errors import Conflict

CopyStatus = Literal[
    "available",
    "on_loan",
    "on_hold",
    "in_transfer",
    "damaged",
    "lost",
    "withdrawn",
    "at_partner",
    "on_reserve",
    "in_repair",
    "missing",
]

# The status names, defined once. They must match the values of ``CopyStatus``.
AVAILABLE = "available"
ON_LOAN = "on_loan"
ON_HOLD = "on_hold"
IN_TRANSFER = "in_transfer"
DAMAGED = "damaged"
LOST = "lost"
WITHDRAWN = "withdrawn"
AT_PARTNER = "at_partner"
ON_RESERVE = "on_reserve"
IN_REPAIR = "in_repair"
MISSING = "missing"

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    AVAILABLE: frozenset({ON_LOAN, ON_HOLD, IN_TRANSFER, WITHDRAWN, AT_PARTNER, ON_RESERVE, IN_REPAIR, MISSING}),
    # on_hold -> on_hold and in_transfer -> in_transfer: the release procedure and transfer arrival
    # may keep a copy held or start a new transfer.
    ON_HOLD: frozenset({ON_LOAN, AVAILABLE, IN_TRANSFER, ON_HOLD, MISSING}),
    ON_LOAN: frozenset({AVAILABLE, ON_HOLD, IN_TRANSFER, DAMAGED, LOST}),
    IN_TRANSFER: frozenset({AVAILABLE, ON_HOLD, IN_TRANSFER}),
    DAMAGED: frozenset({AVAILABLE, ON_HOLD, IN_TRANSFER, WITHDRAWN, IN_REPAIR, MISSING}),
    LOST: frozenset({WITHDRAWN}),
    WITHDRAWN: frozenset(),
    # Lent to a partner library (LIB-ILL-31).
    AT_PARTNER: frozenset({AVAILABLE, LOST}),
    # Kept at the reserve desk for a course (LIB-CRS-20); leaves through the release procedure or when lost.
    ON_RESERVE: frozenset({AVAILABLE, ON_HOLD, IN_TRANSFER, LOST, MISSING}),
    # At the workshop or bindery (LIB-PRE-27); leaves through the release procedure, back to damaged, or lost.
    IN_REPAIR: frozenset({AVAILABLE, ON_HOLD, IN_TRANSFER, DAMAGED, LOST}),
    # Not found in an inventory count (LIB-INV-26); leaves through the release procedure, as lost or withdrawn.
    MISSING: frozenset({AVAILABLE, ON_HOLD, IN_TRANSFER, LOST, WITHDRAWN}),
}

# Statuses that do not count towards a book's lendability or availability totals (LIB-CAT-12, LIB-INV-27).
GONE_STATUSES = (LOST, WITHDRAWN, MISSING)

# Statuses from which a copy can be withdrawn (LIB-CAT-10).
WITHDRAWABLE_STATUSES = (AVAILABLE, DAMAGED, LOST, MISSING)


def invalid_status(copy: Copy, action: str) -> Conflict:
    return Conflict(
        f"Copy {copy.id} has status {copy.status}: {action} is not allowed",
        code="INVALID_COPY_STATUS",
        details={"id": copy.id, "status": copy.status},
    )


def set_status(copy: Copy, new_status: str) -> None:
    """Move ``copy`` to ``new_status``; any transition not listed in 8.2 is ``409 INVALID_COPY_STATUS``."""
    if new_status not in ALLOWED_TRANSITIONS[copy.status]:
        raise invalid_status(copy, f"change to {new_status}")
    copy.status = new_status
