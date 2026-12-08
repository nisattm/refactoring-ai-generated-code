"""Small time arithmetic shared by the staff modules."""

from __future__ import annotations

import datetime

ONE_DAY = datetime.timedelta(days=1)


def minutes_of_day(value: datetime.time) -> int:
    """Minutes since midnight."""
    return value.hour * 60 + value.minute


def hours_from_minutes(minutes: int) -> float:
    """Minutes as hours with one decimal place."""
    return round(minutes / 60, 1)
