"""Constants and pure rules of the donations package.

This file holds the status and decision names, the business limits (offer limit, item limits, estimated value
range, note length), the donor recognition levels, and the small date helpers that several files share. It imports
nothing from the rest of the package, so every other file can use it.
"""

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
DonationStatus = Literal[*DONATION_STATUSES]

# A donation is open while it can still change: offered, accepted or partly received.
OPEN_STATUSES = (STATUS_OFFERED, STATUS_ACCEPTED, STATUS_PARTIALLY_RECEIVED)
# A donation waits for copies to arrive when it was accepted and is not yet fully received.
PENDING_RECEIVE_STATUSES = (STATUS_ACCEPTED, STATUS_PARTIALLY_RECEIVED)

# --- item decisions and decline reasons -----------------------------------------------------------

DECISION_PENDING = "pending"
DECISION_ACCEPTED = "accepted"
DECISION_DECLINED = "declined"

DECISIONS = (DECISION_PENDING, DECISION_ACCEPTED, DECISION_DECLINED)
# The decisions a reviewer can give (an item is ``pending`` until it is reviewed).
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

# --- cancel reasons, item conditions and donor kinds ------------------------------------------------

CANCEL_REASON_DONOR = "donor_request"
CANCEL_REASON_STAFF = "staff_request"
CANCEL_REASON_MEMBER_DEACTIVATED = "member_deactivated"

CONDITION_NEW = "new"
CONDITION_GOOD = "good"
CONDITION_FAIR = "fair"
CONDITION_POOR = "poor"
CONDITIONS = (CONDITION_NEW, CONDITION_GOOD, CONDITION_FAIR, CONDITION_POOR)

DONOR_PERSON = "person"
DONOR_ORGANIZATION = "organization"
DONOR_KINDS = (DONOR_PERSON, DONOR_ORGANIZATION)

# --- limits -----------------------------------------------------------------------------------------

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

# --- donor recognition levels -----------------------------------------------------------------------

LEVEL_NONE = "none"
# The levels above ``none`` in ascending order, with the yearly value that reaches each of them.
LEVEL_TABLE: tuple[tuple[str, Decimal], ...] = (
    ("bronze", Decimal("500.00")),
    ("silver", Decimal("2000.00")),
    ("gold", Decimal("10000.00")),
)
LEVEL_NAMES = (LEVEL_NONE, *(name for name, _ in LEVEL_TABLE))
Level = Literal[*LEVEL_NAMES]
LEVEL_RANK = {name: rank for rank, name in enumerate(LEVEL_NAMES)}
BRONZE, SILVER, GOLD = (threshold for _, threshold in LEVEL_TABLE)


def level_of(value: Decimal) -> Level:
    """The highest level whose threshold the yearly value reaches."""
    for name, threshold in reversed(LEVEL_TABLE):
        if value >= threshold:
            return name
    return LEVEL_NONE


def reached_higher_level(before: Level, after: Level) -> bool:
    return LEVEL_RANK[after] > LEVEL_RANK[before]


# --- dates ----------------------------------------------------------------------------------------


def keep_until(acquired_on: datetime.date) -> datetime.date:
    """The date until which a donated copy must be kept."""
    return acquired_on + datetime.timedelta(days=KEEP_DAYS)


def date_range(days: Iterable[datetime.date]) -> tuple[datetime.date | None, datetime.date | None]:
    """The first and the last of the days, or ``(None, None)`` when there are none."""
    days = list(days)
    if not days:
        return None, None
    return min(days), max(days)


def local_day_range(
    first: datetime.date | None, last: datetime.date | None
) -> tuple[datetime.datetime | None, datetime.datetime | None]:
    """The half-open date-time window ``[start, end)`` in local time that covers the local days ``first`` to
    ``last`` (both included). A bound that is ``None`` (or ``last`` at the end of the calendar) is open."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ) if first is not None else None
    end = None
    if last is not None and last < datetime.date.max:
        end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end
