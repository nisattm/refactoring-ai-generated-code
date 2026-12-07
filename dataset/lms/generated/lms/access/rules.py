"""Constants of module 28 (sections 36.1, 36.2, 36.4 and 36.7)."""

from __future__ import annotations

import datetime
from decimal import Decimal

from lms.access.models import CARD_DAMAGED, CARD_LOST, PASS_UNUSED, PASS_USED
from lms.core.clock import LOCAL_TZ

CARD_FEES = {CARD_LOST: Decimal("25.00"), CARD_DAMAGED: Decimal("10.00")}
REPEAT_FEE = Decimal("50.00")
REPEAT_REPLACEMENTS = 3
REPEAT_WINDOW_DAYS = 365
DAY_PASS_LIMIT = 50
MAX_BAN_DAYS = 365
MAX_CAPACITY = 5000
MAX_DAY_PASS_PRICE = Decimal("100.00")
MAX_REPORT_DAYS = 365
COUNTABLE_PASS_STATUSES = (PASS_USED, PASS_UNUSED)


def _local_start(day: datetime.date) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time.min, LOCAL_TZ)


def day_bounds(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The local start of ``first`` and the local start of the day after ``last``."""
    return _local_start(first), _local_start(last + datetime.timedelta(days=1))


def month_bounds(day: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The local start of the first day of the month of ``day`` and of the first day of the next month."""
    first = day.replace(day=1)
    following = (first + datetime.timedelta(days=32)).replace(day=1)
    return _local_start(first), _local_start(following)
