"""Constants and pure rules of inventory counts.

This file holds the names of the states and results used by the other files of the package, the limits
of the count lifecycle (expiry, the admin limit when applying, the time until a missing copy is lost), the
scope rules of a count (which copies belong to a shelf prefix, which prefixes overlap) and the accuracy
figure of a closed count. It imports no model, so every other file of the package can import it."""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal

from lms.core.clock import LOCAL_TZ
from lms.core.text import normalize

# --- count statuses and cancel reasons ---------------------------------------------------------

COUNT_OPEN = "open"
COUNT_CLOSED = "closed"
COUNT_APPLIED = "applied"
COUNT_CANCELLED = "cancelled"
COUNT_STATUSES = (COUNT_OPEN, COUNT_CLOSED, COUNT_APPLIED, COUNT_CANCELLED)
CANCELLABLE_STATUSES = (COUNT_OPEN, COUNT_CLOSED)

CANCEL_STAFF_REQUEST = "staff_request"
CANCEL_EXPIRED = "expired"

# --- line outcomes -----------------------------------------------------------------------------

OUTCOME_FOUND = "found"
OUTCOME_MISSING = "missing"
OUTCOME_MOVED = "moved"
OUTCOMES = (OUTCOME_FOUND, OUTCOME_MISSING, OUTCOME_MOVED)

# --- scan results ------------------------------------------------------------------------------

RESULT_UNKNOWN = "unknown"
RESULT_DUPLICATE = "duplicate"
RESULT_EXPECTED = "expected"
RESULT_FOUND_LOST = "found_lost"
RESULT_WITHDRAWN = "withdrawn"
RESULT_WRONG_BRANCH = "wrong_branch"
RESULT_UNEXPECTED_STATUS = "unexpected_status"
RESULT_OUT_OF_SCOPE = "out_of_scope"
SCAN_RESULTS = (
    RESULT_UNKNOWN,
    RESULT_DUPLICATE,
    RESULT_EXPECTED,
    RESULT_FOUND_LOST,
    RESULT_WITHDRAWN,
    RESULT_WRONG_BRANCH,
    RESULT_UNEXPECTED_STATUS,
    RESULT_OUT_OF_SCOPE,
)
# Every result except ``expected`` is a problem. The fields of ``schemas.ProblemsOut`` must be these names.
PROBLEM_RESULTS = tuple(result for result in SCAN_RESULTS if result != RESULT_EXPECTED)
# The scan results that change a copy when the count is applied.
APPLIED_SCAN_RESULTS = (RESULT_FOUND_LOST, RESULT_WRONG_BRANCH)

# --- copy statuses -----------------------------------------------------------------------------

COPY_AVAILABLE = "available"
COPY_ON_HOLD = "on_hold"
COPY_DAMAGED = "damaged"
COPY_ON_RESERVE = "on_reserve"
COPY_MISSING = "missing"
COPY_LOST = "lost"
COPY_WITHDRAWN = "withdrawn"

# The statuses a copy has when it is expected on a shelf.
SHELF_STATUSES = (COPY_AVAILABLE, COPY_ON_HOLD, COPY_DAMAGED, COPY_ON_RESERVE)
# The statuses of a copy that cannot be found.
LOST_STATUSES = (COPY_LOST, COPY_MISSING)

# --- other names -------------------------------------------------------------------------------

ROLE_ADMIN = "admin"
# Written by ``missing.found_copy`` and read by the inventory report.
EVENT_COPY_FOUND = "copy_found"

# --- limits ------------------------------------------------------------------------------------

APPLY_ADMIN_LIMIT = 10  # more missing lines than this are applied only by an admin
COUNT_EXPIRY_DAYS = 7  # an open count older than this is cancelled by the processing run
MISSING_LOST_DAYS = 90  # a copy missing for this long becomes lost in the processing run

MIN_YEAR = 2000  # the range of the year of the inventory report
MAX_YEAR = 2100

# --- accuracy ----------------------------------------------------------------------------------

PERCENT = Decimal(100)
ACCURACY_STEP = Decimal("0.1")
ACCURACY_WITHOUT_LINES = Decimal("100.0")


def in_prefix(shelf_location: str | None, prefix: str | None) -> bool:
    """Whether a copy is in the scope of a count; a copy without a shelf location is outside a prefix count."""
    if prefix is None:
        return True
    if shelf_location is None:
        return False
    return normalize(shelf_location).startswith(normalize(prefix))


def prefixes_overlap(a: str | None, b: str | None) -> bool:
    """Whether two counts of a branch overlap: one of them has no prefix, or one prefix starts with the other."""
    if a is None or b is None:
        return True
    x, y = normalize(a), normalize(b)
    return x.startswith(y) or y.startswith(x)


def accuracy(found: int, missing: int) -> Decimal:
    """The share of found copies among the found and the missing ones, in percent, to one decimal place.

    Moved copies do not count. It is 100 when there is nothing to count."""
    if found + missing == 0:
        return ACCURACY_WITHOUT_LINES
    share = Decimal(found) * PERCENT / Decimal(found + missing)
    return share.quantize(ACCURACY_STEP, rounding=ROUND_HALF_UP)


def format_accuracy(value: Decimal) -> str:
    """The accuracy as plain text without an exponent, for example ``"96.7"``."""
    return format(value, "f")


def apply_needs_admin(missing_lines: int, role: str) -> bool:
    """Whether applying a count with this many missing lines is refused to this role."""
    return missing_lines > APPLY_ADMIN_LIMIT and role != ROLE_ADMIN


def local_year_range(year: int) -> tuple[datetime.datetime, datetime.datetime]:
    """The start of ``year`` and the start of the next year in the local time zone."""
    return (
        datetime.datetime(year, 1, 1, tzinfo=LOCAL_TZ),
        datetime.datetime(year + 1, 1, 1, tzinfo=LOCAL_TZ),
    )
