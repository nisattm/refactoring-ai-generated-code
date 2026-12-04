"""Business constants of digital resources: statuses, time windows, member limits and license limits (25.1, 25.2)."""

from __future__ import annotations

import dataclasses
import datetime
from decimal import Decimal

from lms.core.money import ZERO

# --- statuses ----------------------------------------------------------------------------------

LOAN_OPEN = "open"
LOAN_RETURNED = "returned"
LOAN_EXPIRED = "expired"

HOLD_WAITING = "waiting"
HOLD_READY = "ready"
HOLD_FULFILLED = "fulfilled"
HOLD_CANCELLED = "cancelled"
HOLD_EXPIRED = "expired"
# A hold that can still be cancelled (a ``ready`` hold may have lapsed; see ``DigitalHold.is_active``).
HOLD_ACTIVE_STATUSES = (HOLD_WAITING, HOLD_READY)

LICENSE_PENDING = "pending"
LICENSE_ACTIVE = "active"
LICENSE_ENDED = "ended"
LICENSE_CANCELLED = "cancelled"

# --- hold cancel reasons -------------------------------------------------------------------------

CANCEL_MEMBER_REQUEST = "member_request"
CANCEL_STAFF_REQUEST = "staff_request"
CANCEL_MEMBER_DEACTIVATED = "member_deactivated"
CANCEL_RESOURCE_INACTIVE = "resource_inactive"

# --- time windows and limits ---------------------------------------------------------------------

SESSION_LENGTH = datetime.timedelta(minutes=60)
HOLD_KEEP = datetime.timedelta(hours=48)
RENEW_WINDOW = datetime.timedelta(hours=72)
DUE_SOON_WINDOW = datetime.timedelta(hours=24)
DAILY_SESSIONS = 6
DEFAULT_LOAN_DAYS = 14
MIN_LOAN_DAYS = 1
MAX_LOAN_DAYS = 21
DEBT_BLOCK = Decimal("50.00")

# License limits: the cost range and the copies (e-book) or seats (database) of one license.
MIN_COST = ZERO
MAX_COST = Decimal("1000000.00")
MAX_EBOOK_COPIES = 100
MAX_DATABASE_SEATS = 500

# A license can only refer to a purchase order with one of these statuses (LIB-DIG-06).
ORDER_STATUSES_FOR_LICENSE = ("ordered", "partially_received", "received")


@dataclasses.dataclass(frozen=True)
class DigitalRules:
    """One row of the table in 25.2."""

    loans: int
    holds: int
    sessions: int


DIGITAL_RULES: dict[str, DigitalRules] = {
    "student": DigitalRules(5, 5, 1),
    "academic": DigitalRules(10, 10, 2),
    "staff": DigitalRules(5, 5, 1),
    "guest": DigitalRules(0, 0, 0),
}
