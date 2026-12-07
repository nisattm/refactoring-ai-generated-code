"""Pure rules, limits and date helpers of module 19 (section 27).

This file is a leaf: it imports nothing from the other files of ``lms.staff``.
"""

from __future__ import annotations

import datetime
from collections.abc import Iterator
from typing import Protocol

# --- shifts and attendance ---------------------------------------------------------------------------
MIN_REST = datetime.timedelta(hours=11)
CHECK_IN_EARLY = datetime.timedelta(minutes=30)
LATE_GRACE_MINUTES = 5
AUTO_CHECK_OUT = datetime.timedelta(minutes=60)
MINUTES_PER_HOUR = 60
MIN_SHIFT_MINUTES = 120
MAX_SHIFT_MINUTES = 600

# --- staff profiles ----------------------------------------------------------------------------------
FULL_TIME_HOURS = 40
PART_TIME_HOURS = (10, 30)
LEAVE_DEFAULTS: dict[str, int] = {"full_time": 14, "part_time": 7}
MAX_ANNUAL_LEAVE_DAYS = 30

# --- leave -------------------------------------------------------------------------------------------
MAX_LEAVE_DAYS = 30
SICK_BACKDATE_DAYS = 7
SICK_AUTO_APPROVE_DAYS = 2

# --- opening hours and reports -----------------------------------------------------------------------
MAX_OPEN_DAYS = 62
MIN_OPEN_MINUTES = 240
MIN_STAFF_LIMITS = (1, 10)

ONE_DAY = datetime.timedelta(days=1)
HALF_HOUR = datetime.timedelta(minutes=30)


class _Entitlement(Protocol):
    @property
    def started_on(self) -> datetime.date: ...

    @property
    def annual_leave_days(self) -> int: ...


def minutes_of_day(t: datetime.time) -> int:
    return t.hour * MINUTES_PER_HOUR + t.minute


def each_day(first: datetime.date, last: datetime.date) -> Iterator[datetime.date]:
    """The days from ``first`` to ``last``, both included."""
    day = first
    while day <= last:
        yield day
        day += ONE_DAY


def week_bounds(day: datetime.date) -> tuple[datetime.date, datetime.date]:
    first = day - datetime.timedelta(days=day.weekday())
    return first, first + datetime.timedelta(days=6)


def year_bounds(year: int) -> tuple[datetime.date, datetime.date]:
    return datetime.date(year, 1, 1), datetime.date(year, 12, 31)


def format_hours(minutes: int) -> float:
    return round(minutes / MINUTES_PER_HOUR, 1)


def time_problems(start: datetime.time, end: datetime.time) -> list[dict[str, str]]:
    """27.1: ``start_time`` before ``end_time``, 2 to 10 hours long."""
    if start >= end:
        return [{"field": "end_time", "problem": "end_time must be after start_time"}]
    length = minutes_of_day(end) - minutes_of_day(start)
    if not MIN_SHIFT_MINUTES <= length <= MAX_SHIFT_MINUTES:
        return [{"field": "end_time", "problem": "a shift must be 2 to 10 hours long"}]
    return []


def weekly_hours_problems(
    employment: str, weekly_hours: int | None, annual_leave_days: int | None
) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    if employment == "full_time":
        if weekly_hours != FULL_TIME_HOURS:
            problems.append({"field": "weekly_hours", "problem": "weekly_hours must be 40 for full_time"})
    elif weekly_hours is None or not PART_TIME_HOURS[0] <= weekly_hours <= PART_TIME_HOURS[1]:
        problems.append({"field": "weekly_hours", "problem": "weekly_hours must be 10-30 for part_time"})
    if annual_leave_days is None or not 0 <= annual_leave_days <= MAX_ANNUAL_LEAVE_DAYS:
        problems.append({"field": "annual_leave_days", "problem": "annual_leave_days must be 0-30"})
    return problems


def hours_problems(opens_at: datetime.time, closes_at: datetime.time, min_staff: int) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    if opens_at >= closes_at:
        problems.append({"field": "closes_at", "problem": "closes_at must be after opens_at"})
    elif minutes_of_day(closes_at) - minutes_of_day(opens_at) < MIN_OPEN_MINUTES:
        problems.append({"field": "closes_at", "problem": "the branch must be open at least 4 hours"})
    if not MIN_STAFF_LIMITS[0] <= min_staff <= MIN_STAFF_LIMITS[1]:
        problems.append({"field": "min_staff", "problem": "min_staff must be between 1 and 10"})
    return problems


def entitled_days(profile: _Entitlement, year: int) -> int:
    """LIB-STF-40: for the year of ``started_on`` rounded down by the share of the year from that day."""
    if year < profile.started_on.year:
        return 0
    if year > profile.started_on.year:
        return profile.annual_leave_days
    first, last = year_bounds(year)
    total = (last - first).days + 1
    remaining = (last - profile.started_on).days + 1
    return profile.annual_leave_days * remaining // total
