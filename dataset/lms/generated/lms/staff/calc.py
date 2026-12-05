"""Small date and time helpers shared by the staff modules."""

from __future__ import annotations

import datetime
from collections.abc import Iterator

ONE_DAY = datetime.timedelta(days=1)


def minutes_of_day(t: datetime.time) -> int:
    return t.hour * 60 + t.minute


def minutes_to_hours(minutes: int) -> float:
    """Minutes as hours, rounded to one decimal place."""
    return round(minutes / 60, 1)


def year_bounds(year: int) -> tuple[datetime.date, datetime.date]:
    return datetime.date(year, 1, 1), datetime.date(year, 12, 31)


def week_bounds(day: datetime.date) -> tuple[datetime.date, datetime.date]:
    """Monday and Sunday of the week of ``day``."""
    first = day - datetime.timedelta(days=day.weekday())
    return first, first + datetime.timedelta(days=6)


def days_between(first: datetime.date, last: datetime.date) -> Iterator[datetime.date]:
    """Every date from ``first`` to ``last``, both included."""
    day = first
    while day <= last:
        yield day
        day += ONE_DAY
