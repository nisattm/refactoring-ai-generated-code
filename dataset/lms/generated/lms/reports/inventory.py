"""Copy inventory by branch and status (LIB-REP-04)."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.catalog.status import ALLOWED_TRANSITIONS
from lms.reports.schemas import InventoryItemOut

# Order of section 8.2.
STATUS_ORDER = (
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
)
assert set(STATUS_ORDER) == set(ALLOWED_TRANSITIONS)


def inventory(db: Session, branch_id: int | None) -> list[InventoryItemOut]:
    """Copy counts per branch and status; copies without a branch come last."""
    stmt = sa.select(Copy.current_branch_id, Copy.status, sa.func.count(Copy.id)).group_by(
        Copy.current_branch_id, Copy.status
    )
    if branch_id is not None:
        stmt = stmt.where(Copy.current_branch_id == branch_id)
    rows = sorted(
        db.execute(stmt),
        key=lambda row: (row[0] is None, row[0] or 0, STATUS_ORDER.index(row[1])),
    )
    return [InventoryItemOut(branch_id=branch, status=status, copies=copies) for branch, status, copies in rows]
