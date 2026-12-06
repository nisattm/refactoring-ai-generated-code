"""Time helpers shared by the staff modules."""

from __future__ import annotations

import datetime
from collections.abc import Container

from lms.core.calendar import is_working_day

ONE_DAY = datetime.timedelta(days=1)


def minutes_of(t: datetime.time) -> int:
    """Minutes since midnight."""
    return t.hour * 60 + t.minute


def round_hours(minutes: int) -> float:
    """Minutes as hours with one decimal place."""
    return round(minutes / 60, 1)


def working_days(first: datetime.date, last: datetime.date, holidays: Container[datetime.date]) -> int:
    """Working days from ``first`` to ``last``, both included (LIB-COM-05)."""
    total = 0
    day = first
    while day <= last:
        if is_working_day(day, holidays):
            total += 1
        day += ONE_DAY
    return total
