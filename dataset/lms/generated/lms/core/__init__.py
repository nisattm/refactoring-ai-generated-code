"""Module 1: Core. Calendar, clock, money, errors, pagination and database plumbing.

This package re-exports the calendar, clock, holiday and settings API. The other parts
(``db``, ``errors``, ``money``, ``pagination``, ``schemas``, ``text``, ``timeutil``) are imported
from their own submodules.
"""

from lms.core.calendar import (
    add_working_days,
    day_reason,
    is_working_day,
    next_working_day,
    working_days_between,
)
from lms.core.clock import LOCAL_TZ, Clock, FixedClock, SystemClock, local_now, today
from lms.core.holidays import DEFAULT_HOLIDAYS
from lms.core.settings import Settings

__all__ = [
    "DEFAULT_HOLIDAYS",
    "LOCAL_TZ",
    "Clock",
    "FixedClock",
    "Settings",
    "SystemClock",
    "add_working_days",
    "day_reason",
    "is_working_day",
    "local_now",
    "next_working_day",
    "today",
    "working_days_between",
]
