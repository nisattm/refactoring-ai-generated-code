"""Calendar endpoints (section 5.1). Public: no authentication."""

from __future__ import annotations

import datetime
import re
from collections.abc import Callable
from typing import Annotated, TypeVar, cast

from fastapi import APIRouter, Query
from pydantic import BaseModel

from lms.api.common import REQUIRED_PROBLEM, required_date
from lms.api.deps import SettingsDep
from lms.core import calendar as cal
from lms.core.errors import ValidationFailed
from lms.core.holidays import holiday_name

router = APIRouter(prefix="/calendar", tags=["calendar"])

MAX_SPAN_DAYS = 3660
_INT_RE = re.compile(r"^[+-]?\d+$")

T = TypeVar("T")


class HolidayOut(BaseModel):
    date: str
    name: str


class HolidaysOut(BaseModel):
    year: int
    holidays: list[HolidayOut]


class DayOut(BaseModel):
    date: str
    working_day: bool
    reason: str | None


class DateOut(BaseModel):
    date: str


class WorkingDaysOut(BaseModel):
    working_days: int


class _Params:
    """Collects parse problems so that every invalid parameter is reported (LIB-CORE-06)."""

    def __init__(self) -> None:
        self.problems: list[dict[str, str]] = []

    def date(self, name: str, raw: str | None) -> datetime.date | None:
        return required_date(name, raw, self.problems)

    def integer(self, name: str, raw: str | None, low: int, high: int) -> int | None:
        if raw is None:
            self.problems.append({"field": name, "problem": REQUIRED_PROBLEM})
            return None
        text = raw.strip()
        if not _INT_RE.match(text) or not low <= int(text) <= high:
            self.problems.append({"field": name, "problem": f"expected an integer between {low} and {high}"})
            return None
        return int(text)

    def check(self) -> None:
        if self.problems:
            raise ValidationFailed(self.problems)


def _parse_year(year: str | None) -> int:
    """The `year` parameter, or ValidationFailed listing every invalid parameter."""
    p = _Params()
    value = p.integer("year", year, 1900, 2100)
    p.check()
    return cast("int", value)


def _parse_dates(*named: tuple[str, str | None]) -> list[datetime.date]:
    """The `(name, raw)` date parameters, or ValidationFailed listing every invalid parameter."""
    p = _Params()
    values = [p.date(name, raw) for name, raw in named]
    p.check()
    return cast("list[datetime.date]", values)


def _parse_date_and_count(date: str | None, days: str | None) -> tuple[datetime.date, int]:
    """The `date` and `days` parameters, or ValidationFailed listing every invalid parameter."""
    p = _Params()
    value = p.date("date", date)
    count = p.integer("days", days, 1, 365)
    p.check()
    return cast("datetime.date", value), cast("int", count)


def _within_range(compute: Callable[..., T], *args: object) -> T:
    """Run a calendar computation, turning an out-of-range result into a validation error."""
    try:
        return compute(*args)
    except OverflowError:
        raise ValidationFailed.single("date", "date is outside the supported range") from None


@router.get("/holidays", response_model=HolidaysOut)
def holidays(settings: SettingsDep, year: Annotated[str | None, Query()] = None) -> HolidaysOut:
    value = _parse_year(year)
    days = sorted(d for d in settings.holidays if d.year == value)
    return HolidaysOut(year=value, holidays=[HolidayOut(date=d.isoformat(), name=holiday_name(d)) for d in days])


@router.get("/days/{date}", response_model=DayOut)
def day_info(settings: SettingsDep, date: str) -> DayOut:
    (value,) = _parse_dates(("date", date))
    reason = cal.day_reason(value, settings.holidays)
    return DayOut(date=value.isoformat(), working_day=reason is None, reason=reason)


@router.get("/next-working-day", response_model=DateOut)
def next_working_day(settings: SettingsDep, date: Annotated[str | None, Query()] = None) -> DateOut:
    (value,) = _parse_dates(("date", date))
    result = _within_range(cal.next_working_day, value, settings.holidays)
    return DateOut(date=result.isoformat())


@router.get("/add-working-days", response_model=DateOut)
def add_working_days(
    settings: SettingsDep,
    date: Annotated[str | None, Query()] = None,
    days: Annotated[str | None, Query()] = None,
) -> DateOut:
    value, count = _parse_date_and_count(date, days)
    result = _within_range(cal.add_working_days, value, count, settings.holidays)
    return DateOut(date=result.isoformat())


@router.get("/working-days-between", response_model=WorkingDaysOut)
def working_days_between(
    settings: SettingsDep,
    start: Annotated[str | None, Query()] = None,
    end: Annotated[str | None, Query()] = None,
) -> WorkingDaysOut:
    first, last = _parse_dates(("start", start), ("end", end))
    if (last - first).days > MAX_SPAN_DAYS:
        raise ValidationFailed.single("end", f"end must be at most {MAX_SPAN_DAYS} days after start")
    return WorkingDaysOut(working_days=cal.working_days_between(first, last, settings.holidays))
