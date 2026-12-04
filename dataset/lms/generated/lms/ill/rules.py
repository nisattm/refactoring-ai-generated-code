"""Vocabulary, limits and date rules of interlibrary loans.

Holds the status and renewal names, the groups of statuses the services test for, the per-membership
request limits, the partner value limits, the fixed periods and the member due-date rule.
"""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

from lms.core.calendar import is_working_day
from lms.core.money import ZERO

# --- statuses ------------------------------------------------------------------------

# Incoming request statuses (26.2).
REQUESTED = "requested"
SENT = "sent"
REJECTED = "rejected"
RECEIVED = "received"
ON_LOAN = "on_loan"
RETURNED = "returned"
UNCOLLECTED = "uncollected"
CLOSED = "closed"
CANCELLED = "cancelled"
LOST = "lost"

# Outgoing request statuses (REQUESTED, RETURNED and LOST are shared with the incoming ones).
SHIPPED = "shipped"
DECLINED = "declined"

# Renewal states of an incoming request.
RENEWAL_NONE = "none"
RENEWAL_REQUESTED = "requested"
RENEWAL_APPROVED = "approved"
RENEWAL_REFUSED = "refused"

# Reasons for cancelling an incoming request.
CANCEL_MEMBER_REQUEST = "member_request"
CANCEL_STAFF_REQUEST = "staff_request"
CANCEL_MEMBER_DEACTIVATED = "member_deactivated"
# Reasons that are not the member's own decision: the member is notified.
NOTIFIED_CANCEL_REASONS = (CANCEL_STAFF_REQUEST, CANCEL_MEMBER_DEACTIVATED)

# Actions recorded for the activity report.
ACTION_SENT = SENT
ACTION_REJECTED = REJECTED

# --- status groups -------------------------------------------------------------------

# An open incoming request (counts against the member's limit).
OPEN_STATUSES = (REQUESTED, SENT, REJECTED, RECEIVED, ON_LOAN)
CANCELLABLE_STATUSES = (REQUESTED, SENT, REJECTED)
SENDABLE_STATUSES = (REQUESTED, REJECTED)
CLOSABLE_STATUSES = (RETURNED, UNCOLLECTED)
# Incoming requests that count as open for their partner (LIB-ILL-04).
PARTNER_OPEN_INCOMING = (SENT, RECEIVED, ON_LOAN)
# Outgoing requests that count as open for their partner (LIB-ILL-04).
PARTNER_OPEN_OUTGOING = (REQUESTED, SHIPPED)
# The book is at the library and not yet returned to the partner.
RECEIPT_OPEN_STATUSES = (RECEIVED, ON_LOAN)

# --- limits --------------------------------------------------------------------------

# 26.3: open incoming requests per membership type (0: not allowed).
OPEN_LIMITS: dict[str, int] = {"student": 2, "academic": 5, "staff": 2, "guest": 0}

# 26.1: value limits of a partner.
MIN_FEE = ZERO
MAX_REQUEST_FEE = Decimal("50.00")
MAX_DAILY_LATE_FEE = Decimal("10.00")
MIN_PARTNER_OUTGOING = 1
MAX_PARTNER_OUTGOING = 20
MIN_REPLACEMENT_COST = Decimal("0.01")
MAX_REPLACEMENT_COST = Decimal("100000.00")

COLLECT_DAYS = 7  # LIB-ILL-10
MIN_PERIOD_DAYS = 7  # LIB-ILL-11
OUTGOING_DAYS = 28  # LIB-ILL-25
MAX_TRIED_PARTNERS = 3  # LIB-ILL-07
LOCAL_BUFFER_WORKING_DAYS = 3  # LIB-ILL-12


def open_limit(membership_type: str) -> int:
    """The number of open incoming requests a member of this type may have."""
    return OPEN_LIMITS[membership_type]


def iso_or_none(value: datetime.date | None) -> str | None:
    """``YYYY-MM-DD`` of a date, or ``None`` when there is no date."""
    return value.isoformat() if value is not None else None


def member_due_on(partner_due_on: datetime.date, holidays: Container[datetime.date]) -> datetime.date:
    """LIB-ILL-12: the 3rd working day before ``partner_due_on``, counting back from the day before it."""
    day = partner_due_on
    remaining = LOCAL_BUFFER_WORKING_DAYS
    while remaining > 0:
        day -= datetime.timedelta(days=1)
        if is_working_day(day, holidays):
            remaining -= 1
    return day
