"""Constants and pure rules of the inventory counts: statuses, scan results, scope, accuracy and limits."""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal

from lms.core.clock import LOCAL_TZ
from lms.core.text import normalize

# --- copy statuses used by the counts -----------------------------------------------------------

COPY_AVAILABLE = "available"
COPY_ON_HOLD = "on_hold"
COPY_DAMAGED = "damaged"
COPY_ON_RESERVE = "on_reserve"
COPY_MISSING = "missing"
COPY_LOST = "lost"
COPY_WITHDRAWN = "withdrawn"

#: The statuses of a copy that is expected to stand on the shelf; only such copies are in a count.
SHELF_STATUSES = (COPY_AVAILABLE, COPY_ON_HOLD, COPY_DAMAGED, COPY_ON_RESERVE)
#: The statuses of a copy that cannot be found.
LOST_STATUSES = (COPY_LOST, COPY_MISSING)

# --- count statuses and cancel reasons ------------------------------------------------------------

COUNT_OPEN = "open"
COUNT_CLOSED = "closed"
COUNT_APPLIED = "applied"
COUNT_CANCELLED = "cancelled"
COUNT_STATUSES = (COUNT_OPEN, COUNT_CLOSED, COUNT_APPLIED, COUNT_CANCELLED)
#: A count in one of these statuses can still be cancelled.
CANCELLABLE_STATUSES = (COUNT_OPEN, COUNT_CLOSED)

CANCEL_STAFF_REQUEST = "staff_request"
CANCEL_EXPIRED = "expired"

# --- line outcomes ----------------------------------------------------------------------------------

OUTCOME_FOUND = "found"
OUTCOME_MISSING = "missing"
OUTCOME_MOVED = "moved"
LINE_OUTCOMES = (OUTCOME_FOUND, OUTCOME_MISSING, OUTCOME_MOVED)

# --- scan results ---------------------------------------------------------------------------------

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
#: Every scan result except the normal one; the progress of a count reports them as problems.
PROBLEM_RESULTS = tuple(result for result in SCAN_RESULTS if result != RESULT_EXPECTED)
#: The scan results that change a copy when the count is applied.
APPLIED_SCAN_RESULTS = (RESULT_FOUND_LOST, RESULT_WRONG_BRANCH)

# --- other names and limits -------------------------------------------------------------------------

ROLE_ADMIN = "admin"
#: Written to the audit trail when a missing or lost copy is marked as found; the report counts these events.
EVENT_COPY_FOUND = "copy_found"

#: More missing lines than this are applied only by an admin.
APPLY_ADMIN_LIMIT = 10
#: An open count older than this many days is cancelled by the processing.
COUNT_EXPIRY_DAYS = 7
#: A copy that is missing for this many days is marked as lost by the processing.
MISSING_LOST_DAYS = 90

#: The years accepted by the yearly report.
MIN_YEAR = 2000
MAX_YEAR = 2100

ACCURACY_FULL = Decimal("100.0")
ACCURACY_PERCENT = Decimal(100)
ACCURACY_STEP = Decimal("0.1")


def in_prefix(shelf_location: str | None, prefix: str | None) -> bool:
    """Whether a copy is in the scope of a count; a copy without a shelf location is outside a count with a prefix."""
    if prefix is None:
        return True
    if shelf_location is None:
        return False
    return normalize(shelf_location).startswith(normalize(prefix))


def prefixes_overlap(a: str | None, b: str | None) -> bool:
    """Whether two counts of a branch overlap: one has no prefix, or one prefix starts with the other."""
    if a is None or b is None:
        return True
    x, y = normalize(a), normalize(b)
    return x.startswith(y) or y.startswith(x)


def apply_needs_admin(missing_lines: int, role: str) -> bool:
    """Whether applying a count with this many missing lines is refused to ``role``."""
    return missing_lines > APPLY_ADMIN_LIMIT and role != ROLE_ADMIN


def accuracy_value(found: int, missing: int) -> Decimal:
    """The share of found copies among the found and missing ones, in percent, rounded half up to one decimal."""
    if found + missing == 0:
        return ACCURACY_FULL
    return (Decimal(found) * ACCURACY_PERCENT / Decimal(found + missing)).quantize(
        ACCURACY_STEP, rounding=ROUND_HALF_UP
    )


def format_accuracy(value: Decimal) -> str:
    """The accuracy as a plain decimal string, for example ``"87.5"``."""
    return format(value, "f")


def accuracy(found: int, missing: int) -> str:
    """The accuracy of a count as a string; ``"100.0"`` when nothing was found or missing."""
    return format_accuracy(accuracy_value(found, missing))


def local_year_range(year: int) -> tuple[datetime.datetime, datetime.datetime]:
    """The start of ``year`` and the start of the next year, both in the local time zone."""
    return (
        datetime.datetime(year, 1, 1, tzinfo=LOCAL_TZ),
        datetime.datetime(year + 1, 1, 1, tzinfo=LOCAL_TZ),
    )
