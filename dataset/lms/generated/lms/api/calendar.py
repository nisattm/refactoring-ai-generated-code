"""Calendar endpoints (section 5.1). Public: no authentication."""

from __future__ import annotations

import contextlib
import datetime
import re
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Query, Request

from lms.api.calendar_schemas import DateOut, DayOut, HolidayOut, HolidaysOut, WorkingDaysOut
from lms.api.common import REQUIRED_PROBLEM, collect_required_date, settings_of
from lms.core import calendar as cal
from lms.core.errors import ValidationFailed
from lms.core.holidays import holiday_name

router = APIRouter(prefix="/calendar", tags=["calendar"])

MAX_SPAN_DAYS = 3660
_INT_RE = re.compile(r"^[+-]?\d+$")

# Returned for an invalid date parameter. It is never used: ``_Params.check`` raises first.
_INVALID_DATE = datetime.date.min


class _Params:
    """Collects parse problems so that every invalid parameter is reported (LIB-CORE-06).

    The parse methods always return a value of their type. After a problem the value is a
    placeholder, so callers must call ``check`` before they use any parsed value.
    """

    def __init__(self) -> None:
        self.problems: list[dict[str, str]] = []

    def date(self, name: str, raw: str | None) -> datetime.date:
        value = collect_required_date(name, raw, self.problems)
        return value if value is not None else _INVALID_DATE

    def integer(self, name: str, raw: str | None, low: int, high: int) -> int:
        if raw is None:
            self.problems.append({"field": name, "problem": REQUIRED_PROBLEM})
            return low
        text = raw.strip()
        if not _INT_RE.match(text) or not low <= int(text) <= high:
            self.problems.append({"field": name, "problem": f"expected an integer between {low} and {high}"})
            return low
        return int(text)

    def check(self) -> None:
        if self.problems:
            raise ValidationFailed(self.problems)


@contextlib.contextmanager
def _date_overflow() -> Iterator[None]:
    """Report a calendar computation that leaves the supported date range as a validation error."""
    try:
        yield
    except OverflowError:
        raise ValidationFailed.single("date", "date is outside the supported range") from None


@router.get("/holidays", response_model=HolidaysOut)
def holidays(request: Request, year: Annotated[str | None, Query()] = None) -> HolidaysOut:
    p = _Params()
    value = p.integer("year", year, 1900, 2100)
    p.check()
    days = sorted(d for d in settings_of(request).holidays if d.year == value)
    return HolidaysOut(year=value, holidays=[HolidayOut(date=d.isoformat(), name=holiday_name(d)) for d in days])


@router.get("/days/{date}", response_model=DayOut)
def day_info(request: Request, date: str) -> DayOut:
    p = _Params()
    value = p.date("date", date)
    p.check()
    reason = cal.day_reason(value, settings_of(request).holidays)
    return DayOut(date=value.isoformat(), working_day=reason is None, reason=reason)


@router.get("/next-working-day", response_model=DateOut)
def next_working_day(request: Request, date: Annotated[str | None, Query()] = None) -> DateOut:
    p = _Params()
    value = p.date("date", date)
    p.check()
    with _date_overflow():
        result = cal.next_working_day(value, settings_of(request).holidays)
    return DateOut(date=result.isoformat())


@router.get("/add-working-days", response_model=DateOut)
def add_working_days(
    request: Request,
    date: Annotated[str | None, Query()] = None,
    days: Annotated[str | None, Query()] = None,
) -> DateOut:
    p = _Params()
    value = p.date("date", date)
    count = p.integer("days", days, 1, 365)
    p.check()
    with _date_overflow():
        result = cal.add_working_days(value, count, settings_of(request).holidays)
    return DateOut(date=result.isoformat())


@router.get("/working-days-between", response_model=WorkingDaysOut)
def working_days_between(
    request: Request,
    start: Annotated[str | None, Query()] = None,
    end: Annotated[str | None, Query()] = None,
) -> WorkingDaysOut:
    p = _Params()
    first = p.date("start", start)
    last = p.date("end", end)
    p.check()
    if (last - first).days > MAX_SPAN_DAYS:
        raise ValidationFailed.single("end", f"end must be at most {MAX_SPAN_DAYS} days after start")
    return WorkingDaysOut(working_days=cal.working_days_between(first, last, settings_of(request).holidays))
