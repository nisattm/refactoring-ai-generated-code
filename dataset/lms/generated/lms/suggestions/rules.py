"""Rules of purchase suggestions: weights and limits by membership type, fixed limits, statuses and reasons, and
the time windows used by the report and the member summary."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Literal, get_args

from lms.core.clock import LOCAL_TZ

# --- weights and limits ---------------------------------------------------------------------

# Weight of a member in the score of a suggestion; guests cannot take part, so a member who became a guest later
# counts for nothing.
WEIGHTS = {"academic": 2, "student": 1, "staff": 1}
OPEN_LIMITS = {"student": 3, "academic": 10, "staff": 5, "guest": 0}

SUPPORT_LIMIT = 20  # open suggestions one member may support
SUPPORTERS_TO_KEEP = 3  # a member cannot withdraw a suggestion that has this many supporters
REJECTED_DAYS = 180  # the same ISBN cannot be suggested again by the member during this time after a rejection
SUBMITTED_EXPIRY_DAYS = 120  # a submitted suggestion expires this long after it was submitted
APPROVED_EXPIRY_DAYS = 90  # an approved suggestion expires this long after it was reviewed
LIBRARIAN_LIMIT = Decimal("300.00")  # the largest total (quantity times price) a librarian may approve
ADMIN_ROLE = "admin"
MIN_YEAR = 1450
MIN_PRICE = Decimal("0.01")
MAX_PRICE = Decimal("5000.00")
MIN_QUANTITY = 1
MAX_QUANTITY = 10
MAX_LINE_QUANTITY = 100  # copies of one book in one purchase order
REPORT_TOP = 5  # suggestions listed at the top of the report

# --- statuses -------------------------------------------------------------------------------

SUBMITTED = "submitted"
APPROVED = "approved"
ORDERED = "ordered"
AVAILABLE = "available"
REJECTED = "rejected"
WITHDRAWN = "withdrawn"
MERGED = "merged"
EXPIRED = "expired"

OPEN_STATUSES = (SUBMITTED, APPROVED, ORDERED)
APPROVED_OR_LATER = (APPROVED, ORDERED, AVAILABLE)
ORDERED_OR_APPROVED = (APPROVED, ORDERED)
REVIEWABLE_STATUSES = (SUBMITTED, APPROVED)  # may be rejected, or be the target of a merge

WITHDRAW_STATUSES_BY_MEMBER = (SUBMITTED,)
WITHDRAW_STATUSES_BY_STAFF = (SUBMITTED, APPROVED)

# --- reasons --------------------------------------------------------------------------------

RejectReason = Literal["already_owned", "out_of_scope", "too_expensive", "not_available", "other"]
REJECT_REASONS: tuple[str, ...] = get_args(RejectReason)
ALREADY_OWNED = "already_owned"

WITHDRAW_MEMBER_REQUEST = "member_request"  # withdrawn by the member or, for the member, by staff
WITHDRAW_MEMBER_DEACTIVATED = "member_deactivated"


# --- time windows ---------------------------------------------------------------------------


def local_day_range(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The local-time window from the start of ``first`` up to (excluding) the day after ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def local_year_range(year: int) -> tuple[datetime.datetime, datetime.datetime]:
    """The local-time window of a calendar year, the end excluded."""
    return (
        datetime.datetime(year, 1, 1, tzinfo=LOCAL_TZ),
        datetime.datetime(year + 1, 1, 1, tzinfo=LOCAL_TZ),
    )
