"""Business logic of module 6: reservations (LIB-RES-01 to LIB-RES-14).

This is the public entry point of the module; the logic lives in the sibling modules:

- ``queries``: read-only lookups (queue, counts)
- ``events``: audit log entries and notifications
- ``release``: the release procedure (LIB-RES-08) that other modules call when a copy becomes free
- ``creation``: creating a reservation
- ``closing``: cancellation and expiry
- ``lending``: fulfilment by a loan
"""

from __future__ import annotations

from lms.reservations.closing import (
    cancel_for_deactivation,
    cancel_reservation,
    expire_stale_hold,
    process_expired,
)
from lms.reservations.creation import RESERVATION_LIMIT, create_reservation
from lms.reservations.lending import fulfil_for_loan, hold_belongs_to_member
from lms.reservations.queries import (
    book_has_active_reservation,
    count_active,
    get_reservation_or_404,
    queue_position,
)
from lms.reservations.release import HOLD_WORKING_DAYS, make_ready, release_copy

__all__ = [
    "HOLD_WORKING_DAYS",
    "RESERVATION_LIMIT",
    "book_has_active_reservation",
    "cancel_for_deactivation",
    "cancel_reservation",
    "count_active",
    "create_reservation",
    "expire_stale_hold",
    "fulfil_for_loan",
    "get_reservation_or_404",
    "hold_belongs_to_member",
    "make_ready",
    "process_expired",
    "queue_position",
    "release_copy",
]
