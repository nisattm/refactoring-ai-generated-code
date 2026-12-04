"""Rules by membership type and the fixed limits, statuses and reasons of purchase suggestions."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Literal, get_args

from lms.core.clock import LOCAL_TZ

# --- weights and limits by membership type -----------------------------------------------------

# Weight of a member in the score of a suggestion. Guests cannot take part, so a member who became a guest later
# counts for nothing.
WEIGHTS = {"academic": 2, "student": 1, "staff": 1}
OPEN_LIMITS = {"student": 3, "academic": 10, "staff": 5, "guest": 0}


def weight_of(membership_type: str) -> int:
    """The weight of one membership type in a score (0 for types that do not count)."""
    return WEIGHTS.get(membership_type, 0)


# --- fixed limits -------------------------------------------------------------------------------

# How many open suggestions one member may support at the same time.
SUPPORT_LIMIT = 20
# A member may withdraw their own suggestion only while it has fewer supporters than this.
SUPPORTERS_TO_KEEP = 3
# A member may not suggest the same ISBN again for this many days after a rejection.
REJECTED_DAYS = 180
# Days after which a submitted suggestion (counted from submission) expires.
SUBMITTED_EXPIRY_DAYS = 120
# Days after which an approved suggestion (counted from its review) expires.
APPROVED_EXPIRY_DAYS = 90
# Librarians may approve a total (quantity times price) up to this amount; more needs an administrator.
LIBRARIAN_LIMIT = Decimal("300.00")
ADMIN_ROLE = "admin"
MIN_YEAR = 1450

# Price of one copy in an approval, in lira.
MIN_PRICE = Decimal("0.01")
MAX_PRICE = Decimal("5000.00")
# Copies of one suggestion in an approval.
MIN_QUANTITY = 1
MAX_QUANTITY = 10
# Copies of one book that the suggestions of one purchase order may add up to.
MAX_LINE_QUANTITY = 100

# Number of suggestions in the top list of the report.
REPORT_TOP = 5

# --- statuses -----------------------------------------------------------------------------------

SUBMITTED = "submitted"
APPROVED = "approved"
ORDERED = "ordered"
AVAILABLE = "available"
REJECTED = "rejected"
WITHDRAWN = "withdrawn"
MERGED = "merged"
EXPIRED = "expired"

SuggestionStatus = Literal[
    "submitted", "approved", "ordered", "available", "rejected", "withdrawn", "merged", "expired"
]
STATUSES: tuple[str, ...] = get_args(SuggestionStatus)

# Suggestions that still take part in limits, support and duplicate checks.
OPEN_STATUSES = (SUBMITTED, APPROVED, ORDERED)
# Suggestions whose book was approved and is not rejected or withdrawn since.
APPROVED_OR_LATER = (APPROVED, ORDERED, AVAILABLE)
ORDERED_OR_APPROVED = (APPROVED, ORDERED)
# Suggestions a librarian may still reject, or merge into.
SUBMITTED_OR_APPROVED = (SUBMITTED, APPROVED)

# --- reasons ------------------------------------------------------------------------------------

ALREADY_OWNED = "already_owned"
RejectReason = Literal["already_owned", "out_of_scope", "too_expensive", "not_available", "other"]
REJECT_REASONS: tuple[str, ...] = get_args(RejectReason)

WITHDRAW_MEMBER_REQUEST = "member_request"
WITHDRAW_MEMBER_DEACTIVATED = "member_deactivated"

# A member withdraws only a submitted suggestion; staff may also withdraw an approved one.
WITHDRAW_STATUSES_BY_MEMBER = (SUBMITTED,)
WITHDRAW_STATUSES_BY_STAFF = (SUBMITTED, APPROVED)


# --- local time ---------------------------------------------------------------------------------


def local_day_range(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """Start (included) and end (excluded) of the local days ``first`` to ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def local_year_range(year: int) -> tuple[datetime.datetime, datetime.datetime]:
    """Start (included) and end (excluded) of a local calendar year."""
    return datetime.datetime(year, 1, 1, tzinfo=LOCAL_TZ), datetime.datetime(year + 1, 1, 1, tzinfo=LOCAL_TZ)
