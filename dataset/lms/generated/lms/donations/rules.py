"""Constants and pure rules of the donations package.

This file holds the vocabularies (donation statuses, item decisions, cancel and decline reasons, donor kinds),
the business limits, the donor recognition levels and the helpers for date windows. It imports nothing from the
other files of the package, so that every one of them can use it."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from decimal import Decimal
from typing import Final, Literal, get_args

from lms.core.clock import LOCAL_TZ

# --- vocabularies -----------------------------------------------------------------------------

DonorKind = Literal["person", "organization"]
DonationStatus = Literal["offered", "accepted", "rejected", "partially_received", "received", "expired", "cancelled"]
Decision = Literal["pending", "accepted", "declined"]
DeclineReason = Literal["duplicate", "poor_condition", "out_of_scope", "too_old", "other"]
CancelReason = Literal["donor_request", "staff_request", "member_deactivated"]
Level = Literal["none", "bronze", "silver", "gold"]

DONOR_KINDS: tuple[DonorKind, ...] = get_args(DonorKind)
DECLINE_REASONS: tuple[DeclineReason, ...] = get_args(DeclineReason)

KIND_PERSON: Final = "person"
KIND_ORGANIZATION: Final = "organization"

STATUS_OFFERED: Final = "offered"
STATUS_ACCEPTED: Final = "accepted"
STATUS_REJECTED: Final = "rejected"
STATUS_PARTIALLY_RECEIVED: Final = "partially_received"
STATUS_RECEIVED: Final = "received"
STATUS_EXPIRED: Final = "expired"
STATUS_CANCELLED: Final = "cancelled"

# A donor with a donation in one of these statuses cannot be deactivated, and counts for the offer limit.
OPEN_STATUSES = (STATUS_OFFERED, STATUS_ACCEPTED, STATUS_PARTIALLY_RECEIVED)
# Statuses in which copies can still be received (and which can expire).
PENDING_RECEIVE_STATUSES = (STATUS_ACCEPTED, STATUS_PARTIALLY_RECEIVED)

DECISION_PENDING: Final = "pending"
DECISION_ACCEPTED: Final = "accepted"
DECISION_DECLINED: Final = "declined"

DECLINE_DUPLICATE: Final = "duplicate"
DECLINE_POOR_CONDITION: Final = "poor_condition"
DECLINE_TOO_OLD: Final = "too_old"

CANCEL_REASON_DONOR: Final = "donor_request"
CANCEL_REASON_STAFF: Final = "staff_request"
CANCEL_REASON_MEMBER_DEACTIVATED: Final = "member_deactivated"

# The statuses in which a donation can be cancelled, by the reason (that is, by who cancels it).
CANCELLABLE_STATUSES_BY_REASON: dict[str, tuple[str, ...]] = {
    CANCEL_REASON_DONOR: (STATUS_OFFERED,),
    CANCEL_REASON_STAFF: (STATUS_OFFERED, STATUS_ACCEPTED),
}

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

LEVEL_NONE: Final = "none"
# The levels above "none", from the lowest to the highest, with the yearly value that reaches them.
LEVEL_TABLE: tuple[tuple[Level, Decimal], ...] = (
    ("bronze", Decimal("500.00")),
    ("silver", Decimal("2000.00")),
    ("gold", Decimal("10000.00")),
)
LEVEL_RANK: dict[str, int] = {LEVEL_NONE: 0, **{name: rank for rank, (name, _) in enumerate(LEVEL_TABLE, start=1)}}

_THRESHOLDS = dict(LEVEL_TABLE)
BRONZE = _THRESHOLDS["bronze"]
SILVER = _THRESHOLDS["silver"]
GOLD = _THRESHOLDS["gold"]


def level_of(value: Decimal) -> Level:
    """LIB-DON-31."""
    for name, threshold in reversed(LEVEL_TABLE):
        if value >= threshold:
            return name
    return LEVEL_NONE


def reached_higher_level(before: Level, after: Level) -> bool:
    """True when ``after`` is a higher level than ``before``."""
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
    """The half-open window ``[start, end)`` of the local days ``first`` to ``last``, both included.

    A bound that is ``None`` is open. ``end`` is also ``None`` when ``last`` is the last date that exists."""
    start = _day_start(first) if first is not None else None
    end = None
    if last is not None and last < datetime.date.max:
        end = _day_start(last + datetime.timedelta(days=1))
    return start, end


def date_range(days: Iterable[datetime.date]) -> tuple[datetime.date | None, datetime.date | None]:
    """The first and the last of the dates, or ``(None, None)`` when there are none."""
    days = list(days)
    if not days:
        return None, None
    return min(days), max(days)
