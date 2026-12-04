"""Constants and pure rules of donations: statuses, decisions and reasons, business limits, recognition levels
(donor levels), the retention period of donated copies and the local day windows used by lists and reports.

This file imports nothing from the other files of the package, so every file of the package and other modules
(for example the catalog) can use it."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from decimal import Decimal
from typing import Literal

from lms.core.clock import LOCAL_TZ

# --- donation statuses ------------------------------------------------------------------------

STATUS_OFFERED = "offered"
STATUS_ACCEPTED = "accepted"
STATUS_REJECTED = "rejected"
STATUS_PARTIALLY_RECEIVED = "partially_received"
STATUS_RECEIVED = "received"
STATUS_EXPIRED = "expired"
STATUS_CANCELLED = "cancelled"

DONATION_STATUSES = (
    STATUS_OFFERED,
    STATUS_ACCEPTED,
    STATUS_REJECTED,
    STATUS_PARTIALLY_RECEIVED,
    STATUS_RECEIVED,
    STATUS_EXPIRED,
    STATUS_CANCELLED,
)

#: Donations that are still being worked on (they block the deactivation of a donor or a branch).
OPEN_STATUSES = (STATUS_OFFERED, STATUS_ACCEPTED, STATUS_PARTIALLY_RECEIVED)
#: Donations whose accepted items can still be received.
PENDING_RECEIVE_STATUSES = (STATUS_ACCEPTED, STATUS_PARTIALLY_RECEIVED)

# --- item decisions and decline reasons -------------------------------------------------------

DECISION_PENDING = "pending"
DECISION_ACCEPTED = "accepted"
DECISION_DECLINED = "declined"

ITEM_DECISIONS = (DECISION_PENDING, DECISION_ACCEPTED, DECISION_DECLINED)
#: The decisions a reviewer can send (``pending`` is only the state before the review).
REVIEW_DECISIONS = (DECISION_ACCEPTED, DECISION_DECLINED)

DECLINE_DUPLICATE = "duplicate"
DECLINE_POOR_CONDITION = "poor_condition"
DECLINE_OUT_OF_SCOPE = "out_of_scope"
DECLINE_TOO_OLD = "too_old"
DECLINE_OTHER = "other"

DECLINE_REASONS = (
    DECLINE_DUPLICATE,
    DECLINE_POOR_CONDITION,
    DECLINE_OUT_OF_SCOPE,
    DECLINE_TOO_OLD,
    DECLINE_OTHER,
)

# --- cancel reasons ---------------------------------------------------------------------------

CANCEL_REASON_DONOR = "donor_request"
CANCEL_REASON_STAFF = "staff_request"
CANCEL_REASON_MEMBER_DEACTIVATED = "member_deactivated"

# --- donors and item conditions ---------------------------------------------------------------

KIND_PERSON = "person"
KIND_ORGANIZATION = "organization"
DONOR_KINDS = (KIND_PERSON, KIND_ORGANIZATION)

CONDITION_NEW = "new"
CONDITION_GOOD = "good"
CONDITION_FAIR = "fair"
CONDITION_POOR = "poor"
CONDITIONS = (CONDITION_NEW, CONDITION_GOOD, CONDITION_FAIR, CONDITION_POOR)

# --- limits -----------------------------------------------------------------------------------

OFFER_LIMIT = 3
EXPECTED_DAYS = 14
KEEP_DAYS = 180
TOO_OLD_YEARS = 30
DUPLICATE_COPIES = 3
MAX_ITEMS = 30
MAX_TOTAL_QUANTITY = 100
MAX_ITEM_QUANTITY = 20
MIN_PUBLICATION_YEAR = 1450
MAX_NOTE_LENGTH = 500
MIN_ESTIMATED = Decimal("0.01")
MAX_ESTIMATED = Decimal("5000.00")

# --- recognition levels -----------------------------------------------------------------------

#: The levels in ascending order with the least value per year that reaches each of them.
LEVELS: tuple[tuple[str, Decimal], ...] = (
    ("none", Decimal("0.00")),
    ("bronze", Decimal("500.00")),
    ("silver", Decimal("2000.00")),
    ("gold", Decimal("10000.00")),
)

LEVEL_NAMES = tuple(name for name, _ in LEVELS)
LEVEL_NONE = LEVEL_NAMES[0]
LEVEL_RANK = {name: rank for rank, name in enumerate(LEVEL_NAMES)}

Level = Literal[*LEVEL_NAMES]  # the values of ``LEVELS``


def level_of(value: Decimal) -> Level:
    """LIB-DON-31: the highest level whose threshold the yearly value reaches."""
    for name, threshold in reversed(LEVELS):
        if value >= threshold:
            return name  # type: ignore[return-value]
    return LEVEL_NONE  # type: ignore[return-value]


def reached_higher_level(before: str, after: str) -> bool:
    """Whether ``after`` is a higher level than ``before``."""
    return LEVEL_RANK[after] > LEVEL_RANK[before]


# --- dates ------------------------------------------------------------------------------------


def keep_until(acquired_on: datetime.date) -> datetime.date:
    """LIB-DON-25."""
    return acquired_on + datetime.timedelta(days=KEEP_DAYS)


def _day_start(day: datetime.date) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time.min, LOCAL_TZ)


def local_day_range(
    first: datetime.date | None, last: datetime.date | None
) -> tuple[datetime.datetime | None, datetime.datetime | None]:
    """The half-open window ``[start, end)`` of the local days ``first`` to ``last`` (both included).

    A missing bound gives ``None``; so does ``last`` equal to the largest date, which has no following day."""
    start = _day_start(first) if first is not None else None
    end = None
    if last is not None and last < datetime.date.max:
        end = _day_start(last + datetime.timedelta(days=1))
    return start, end


def date_range(days: Iterable[datetime.date]) -> tuple[datetime.date | None, datetime.date | None]:
    """The first and the last of the days, ``(None, None)`` when there are none."""
    days = list(days)
    if not days:
        return None, None
    return min(days), max(days)
