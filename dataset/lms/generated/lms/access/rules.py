"""Constants and small helpers of module 28 (sections 36.1, 36.2, 36.4 and 36.7)."""

from __future__ import annotations

import datetime
from decimal import Decimal

from lms.core.clock import LOCAL_TZ

CARD_FEES = {"lost": Decimal("25.00"), "damaged": Decimal("10.00")}
REPEAT_FEE = Decimal("50.00")
REPEAT_REPLACEMENTS = 3
REPEAT_WINDOW_DAYS = 365
DAY_PASS_LIMIT = 50
MAX_BAN_DAYS = 365
MAX_CAPACITY = 5000
MAX_DAY_PASS_PRICE = Decimal("100.00")
MAX_REPORT_DAYS = 365

# card statuses
CARD_ACTIVE = "active"
CARD_EXPIRED = "expired"
CARD_REVOKED = "revoked"
CARD_LOST = "lost"

# day pass statuses
PASS_UNUSED = "unused"
PASS_USED = "used"
PASS_CANCELLED = "cancelled"

# ways a visit is closed
CLOSED_BY_EXIT = "exit"
CLOSED_BY_STAFF = "staff"
CLOSED_BY_CLOSING = "closing"


def day_start(day: datetime.date) -> datetime.datetime:
    """Midnight at the start of a local date."""
    return datetime.datetime.combine(day, datetime.time.min, LOCAL_TZ)
