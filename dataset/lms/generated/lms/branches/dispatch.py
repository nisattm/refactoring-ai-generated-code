"""Start of a transfer (LIB-BR-05).

Kept apart from ``lms.branches.transfers`` because the reservations module starts
transfers too, while arrival handling depends on the reservations module.
"""

from __future__ import annotations

import datetime
from collections.abc import Container

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.branches.models import TRANSFER_IN_TRANSIT, Transfer
from lms.catalog.models import Copy
from lms.catalog.status import set_status
from lms.core.calendar import add_working_days

TRANSFER_WORKING_DAYS = 2


def start_transfer(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    copy: Copy,
    to_branch_id: int,
    reason: str,
    holidays: Container[datetime.date],
    reservation_id: int | None = None,
) -> Transfer:
    """LIB-BR-05: the copy becomes ``in_transfer`` and has no current branch until it arrives."""
    assert copy.current_branch_id is not None
    started_on = now.date()
    transfer = Transfer(
        copy_id=copy.id,
        from_branch_id=copy.current_branch_id,
        to_branch_id=to_branch_id,
        reason=reason,
        reservation_id=reservation_id,
        started_on=started_on,
        expected_on=add_working_days(started_on, TRANSFER_WORKING_DAYS, holidays),
        status=TRANSFER_IN_TRANSIT,
    )
    set_status(copy, "in_transfer")
    copy.current_branch_id = None
    db.add(transfer)
    db.flush()
    record(
        db,
        at=now,
        event="transfer_started",
        actor_user_id=actor_user_id,
        entity_type="transfer",
        entity_id=transfer.id,
        details={
            "copy_id": copy.id,
            "from_branch_id": transfer.from_branch_id,
            "to_branch_id": to_branch_id,
            "reason": reason,
            "reservation_id": reservation_id,
            "expected_on": transfer.expected_on.isoformat(),
        },
    )
    return transfer
