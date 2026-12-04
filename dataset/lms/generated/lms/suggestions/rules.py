"""Rules of the purchase suggestions: limits by membership type, fixed limits, statuses and reasons."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Literal, get_args

from lms.core.clock import LOCAL_TZ

# --- statuses and reasons -------------------------------------------------------------------

SuggestionStatus = Literal[
    "submitted", "approved", "ordered", "available", "rejected", "withdrawn", "merged", "expired"
]
RejectReason = Literal["already_owned", "out_of_scope", "too_expensive", "not_available", "other"]

SUBMITTED = "submitted"
APPROVED = "approved"
ORDERED = "ordered"
AVAILABLE = "available"
REJECTED = "rejected"
WITHDRAWN = "withdrawn"
MERGED = "merged"
EXPIRED = "expired"

STATUSES: tuple[str, ...] = get_args(SuggestionStatus)

# Statuses that take part in limits, duplicate checks and the member's view.
OPEN_STATUSES = (SUBMITTED, APPROVED, ORDERED)
# Statuses of a suggestion that was accepted by the library at some point and not given up since.
APPROVED_OR_LATER = (APPROVED, ORDERED, AVAILABLE)
# Statuses in which a book is still waiting to be bought.
ORDERED_OR_APPROVED = (APPROVED, ORDERED)
# Statuses in which a librarian may still reject a suggestion or merge another one into it.
SUBMITTED_OR_APPROVED = (SUBMITTED, APPROVED)

ALREADY_OWNED = "already_owned"
REJECT_REASONS: tuple[str, ...] = get_args(RejectReason)

WITHDRAW_REASON_MEMBER_REQUEST = "member_request"
WITHDRAW_REASON_MEMBER_DEACTIVATED = "member_deactivated"
# A member can withdraw only a submitted suggestion; staff can withdraw an approved one as well.
WITHDRAW_STATUSES_BY_MEMBER = (SUBMITTED,)
WITHDRAW_STATUSES_BY_STAFF = (SUBMITTED, APPROVED)

# --- limits ---------------------------------------------------------------------------------

# Weight of a member in the score of a suggestion; guests cannot take part, so a member who became a guest later
# counts for nothing.
WEIGHTS = {"academic": 2, "student": 1, "staff": 1}
OPEN_LIMITS = {"student": 3, "academic": 10, "staff": 5, "guest": 0}

SUPPORT_LIMIT = 20  # open suggestions one member may support
SUPPORTERS_TO_KEEP = 3  # a member cannot withdraw a suggestion that has this many supporters
REJECTED_DAYS = 180  # days during which the same ISBN cannot be suggested again by the member
SUBMITTED_EXPIRY_DAYS = 120  # a submitted suggestion expires after this many days
APPROVED_EXPIRY_DAYS = 90  # an approved suggestion expires this many days after its review
ADMIN_ROLE = "admin"
LIBRARIAN_LIMIT = Decimal("300.00")  # the largest total (quantity times price) a librarian may approve
MIN_YEAR = 1450
MIN_QUANTITY = 1
MAX_QUANTITY = 10  # copies in one approval
MAX_LINE_QUANTITY = 100  # copies of one book in one purchase order
MIN_PRICE = Decimal("0.01")
MAX_PRICE = Decimal("5000.00")
REPORT_TOP = 5  # suggestions in the "top" list of the report

# --- time windows ---------------------------------------------------------------------------


def local_day_range(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """Start (inclusive) of the local day ``first`` and end (exclusive) of the local day ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def local_year_range(year: int) -> tuple[datetime.datetime, datetime.datetime]:
    """Start (inclusive) of the local year and the start (exclusive) of the next one."""
    return local_day_range(datetime.date(year, 1, 1), datetime.date(year, 12, 31))
