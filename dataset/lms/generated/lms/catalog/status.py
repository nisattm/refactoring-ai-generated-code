"""Copy statuses and allowed transitions (section 8.2)."""

from __future__ import annotations

from typing import Final, Literal, get_args

from lms.catalog.models import Copy
from lms.core.errors import Conflict

CopyStatus = Literal["available", "on_loan", "on_hold", "in_transfer", "damaged", "lost", "withdrawn"]

# Names of the statuses; the transition table below is written with them.
AVAILABLE: Final = "available"
ON_LOAN: Final = "on_loan"
ON_HOLD: Final = "on_hold"
IN_TRANSFER: Final = "in_transfer"
DAMAGED: Final = "damaged"
LOST: Final = "lost"
WITHDRAWN: Final = "withdrawn"

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    AVAILABLE: frozenset({ON_LOAN, ON_HOLD, IN_TRANSFER, WITHDRAWN}),
    # on_hold -> on_hold and in_transfer -> in_transfer: the release procedure and transfer arrival
    # may keep a copy held or start a new transfer.
    ON_HOLD: frozenset({ON_LOAN, AVAILABLE, IN_TRANSFER, ON_HOLD}),
    ON_LOAN: frozenset({AVAILABLE, ON_HOLD, IN_TRANSFER, DAMAGED, LOST}),
    IN_TRANSFER: frozenset({AVAILABLE, ON_HOLD, IN_TRANSFER}),
    DAMAGED: frozenset({AVAILABLE, ON_HOLD, IN_TRANSFER, WITHDRAWN}),
    LOST: frozenset({WITHDRAWN}),
    WITHDRAWN: frozenset(),
}

# The status names, the Literal and the table must describe the same set of statuses.
_ALL_STATUSES = {AVAILABLE, ON_LOAN, ON_HOLD, IN_TRANSFER, DAMAGED, LOST, WITHDRAWN}
if _ALL_STATUSES != set(get_args(CopyStatus)) or _ALL_STATUSES != set(ALLOWED_TRANSITIONS):
    raise RuntimeError("CopyStatus, the status constants and ALLOWED_TRANSITIONS are out of sync")

# Statuses that do not count towards a book's lendability or availability totals (LIB-CAT-12).
GONE_STATUSES = (LOST, WITHDRAWN)

# Statuses a copy may be withdrawn from (LIB-CAT-10): derived from the transition table.
WITHDRAWABLE_STATUSES = frozenset(status for status, targets in ALLOWED_TRANSITIONS.items() if WITHDRAWN in targets)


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
