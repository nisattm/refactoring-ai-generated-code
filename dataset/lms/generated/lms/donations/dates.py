"""Date helpers shared by the files of module 22."""

from __future__ import annotations

import datetime

from lms.core.clock import LOCAL_TZ
from lms.core.timeutil import format_datetime


def day_start(day: datetime.date) -> datetime.datetime:
    """Midnight at the start of ``day`` in local time."""
    return datetime.datetime.combine(day, datetime.time.min, LOCAL_TZ)


def optional_datetime(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def optional_date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None
