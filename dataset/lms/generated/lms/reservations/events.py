"""Audit and notification side effects of reservation events (module 6)."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.notifications.service import notify_reservation
from lms.reservations.models import Reservation

_NOTIFIED_EVENTS = frozenset({"reservation_ready", "reservation_in_transit", "reservation_expired"})


def emit(
    db: Session,
    now: datetime.datetime,
    event: str,
    reservation: Reservation,
    actor_user_id: int | None,
    **extra: Any,
) -> None:
    """Report a reservation event (section 13) to the audit log and, where LIB-NOT-01 says so, notify the member."""
    details: dict[str, Any] = {
        "book_id": reservation.book_id,
        "member_id": reservation.member_id,
        "pickup_branch_id": reservation.pickup_branch_id,
        "copy_id": reservation.copy_id,
    }
    details.update(extra)
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="reservation",
        entity_id=reservation.id,
        details=details,
    )
    if event in _NOTIFIED_EVENTS or (event == "reservation_cancelled" and extra.get("reason") != "member_request"):
        notify_reservation(db, now, event, reservation)
