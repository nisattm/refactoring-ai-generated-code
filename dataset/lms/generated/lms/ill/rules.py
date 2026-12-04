"""Status vocabulary, limits and date rules of interlibrary loans.

Holds the status, renewal and cancel-reason literals with the status groups built from them, the
limits on open requests and on partner values, and the due-date rule for members.
"""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

from lms.core.calendar import is_working_day

# --- statuses of incoming requests and outgoing requests ---------------------------------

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
SHIPPED = "shipped"
DECLINED = "declined"

# --- renewal states of an incoming request ------------------------------------------------

RENEWAL_NONE = "none"
RENEWAL_REQUESTED = "requested"
RENEWAL_APPROVED = "approved"
RENEWAL_REFUSED = "refused"

# --- reasons for cancelling an incoming request -------------------------------------------

CANCEL_MEMBER_REQUEST = "member_request"
CANCEL_STAFF_REQUEST = "staff_request"
CANCEL_MEMBER_DEACTIVATED = "member_deactivated"

# --- status groups -------------------------------------------------------------------------

# An open incoming request counts against the member's limit.
OPEN_STATUSES = (REQUESTED, SENT, REJECTED, RECEIVED, ON_LOAN)
CANCELLABLE_STATUSES = (REQUESTED, SENT, REJECTED)
SENDABLE_STATUSES = (REQUESTED, REJECTED)
CLOSABLE_STATUSES = (RETURNED, UNCOLLECTED)
# Requests or outgoing requests that are still open for a partner (LIB-ILL-04).
PARTNER_OPEN_INCOMING = (SENT, RECEIVED, ON_LOAN)
PARTNER_OPEN_OUTGOING = (REQUESTED, SHIPPED)
# The book is at the library: waiting for the member or with the member.
RECEIPT_OPEN_STATUSES = (RECEIVED, ON_LOAN)

# --- limits ----------------------------------------------------------------------------------

# Open incoming requests per membership type (0: not allowed).
OPEN_LIMITS: dict[str, int] = {"student": 2, "academic": 5, "staff": 2, "guest": 0}

# Value limits of a partner.
MIN_FEE = Decimal("0.00")
MAX_REQUEST_FEE = Decimal("50.00")
MAX_DAILY_LATE_FEE = Decimal("10.00")
MIN_PARTNER_OUTGOING = 1
MAX_PARTNER_OUTGOING = 20

# Value limits of the replacement cost of a received book.
MIN_REPLACEMENT_COST = Decimal("0.01")
MAX_REPLACEMENT_COST = Decimal("100000.00")

# --- periods ---------------------------------------------------------------------------------

COLLECT_DAYS = 7  # LIB-ILL-10
MIN_PERIOD_DAYS = 7  # LIB-ILL-11
OUTGOING_DAYS = 28  # LIB-ILL-25
MAX_TRIED_PARTNERS = 3  # LIB-ILL-07
LOCAL_BUFFER_WORKING_DAYS = 3  # LIB-ILL-12


def member_due_on(partner_due_on: datetime.date, holidays: Container[datetime.date]) -> datetime.date:
    """LIB-ILL-12: the 3rd working day before ``partner_due_on``, counting back from the day before it."""
    day = partner_due_on
    remaining = LOCAL_BUFFER_WORKING_DAYS
    while remaining > 0:
        day -= datetime.timedelta(days=1)
        if is_working_day(day, holidays):
            remaining -= 1
    return day
