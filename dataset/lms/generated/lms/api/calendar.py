"""Calendar endpoints (section 5.1). Public: no authentication."""

from __future__ import annotations

import datetime
import re
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from lms.api import _common
from lms.core import calendar as cal
from lms.core.errors import ValidationFailed
from lms.core.holidays import holiday_name
from lms.core.settings import Settings

router = APIRouter(prefix="/calendar", tags=["calendar"])

MAX_SPAN_DAYS = 3660
FIELD_REQUIRED_PROBLEM = _common.FIELD_REQUIRED_PROBLEM
_INT_RE = re.compile(r"^[+-]?\d+$")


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


def _parse_integer(name: str, raw: str | None, low: int, high: int, problems: list[dict[str, str]]) -> int | None:
    """An integer parameter in ``low..high``; a missing or invalid one is appended to ``problems``."""
    if raw is None:
        problems.append({"field": name, "problem": FIELD_REQUIRED_PROBLEM})
        return None
    text = raw.strip()
    if not _INT_RE.match(text) or not low <= int(text) <= high:
        problems.append({"field": name, "problem": f"expected an integer between {low} and {high}"})
        return None
    return int(text)


# The functions below validate all parameters of a route together, so that every invalid parameter is
# reported (LIB-CORE-06).


def _year_param(raw: str | None) -> int:
    problems: list[dict[str, str]] = []
    year = _parse_integer("year", raw, 1900, 2100, problems)
    if year is None:
        raise ValidationFailed(problems)
    return year


def _date_param(raw: str | None) -> datetime.date:
    problems: list[dict[str, str]] = []
    value = _common.parse_required_date("date", raw, problems)
    if value is None:
        raise ValidationFailed(problems)
    return value


def _date_and_days_params(date: str | None, days: str | None) -> tuple[datetime.date, int]:
    problems: list[dict[str, str]] = []
    value = _common.parse_required_date("date", date, problems)
    count = _parse_integer("days", days, 1, 365, problems)
    if value is None or count is None:
        raise ValidationFailed(problems)
    return value, count


def _start_end_params(start: str | None, end: str | None) -> tuple[datetime.date, datetime.date]:
    problems: list[dict[str, str]] = []
    first = _common.parse_required_date("start", start, problems)
    last = _common.parse_required_date("end", end, problems)
    if first is None or last is None:
        raise ValidationFailed(problems)
    return first, last


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _overflow() -> ValidationFailed:
    return ValidationFailed.single("date", "date is outside the supported range")


@router.get("/holidays", response_model=HolidaysOut)
def holidays(request: Request, year: Annotated[str | None, Query()] = None) -> HolidaysOut:
    value = _year_param(year)
    days = sorted(d for d in _settings(request).holidays if d.year == value)
    return HolidaysOut(year=value, holidays=[HolidayOut(date=d.isoformat(), name=holiday_name(d)) for d in days])


@router.get("/days/{date}", response_model=DayOut)
def day_info(request: Request, date: str) -> DayOut:
    value = _date_param(date)
    reason = cal.day_reason(value, _settings(request).holidays)
    return DayOut(date=value.isoformat(), working_day=reason is None, reason=reason)


@router.get("/next-working-day", response_model=DateOut)
def next_working_day(request: Request, date: Annotated[str | None, Query()] = None) -> DateOut:
    value = _date_param(date)
    try:
        result = cal.next_working_day(value, _settings(request).holidays)
    except OverflowError:
        raise _overflow() from None
    return DateOut(date=result.isoformat())


@router.get("/add-working-days", response_model=DateOut)
def add_working_days(
    request: Request,
    date: Annotated[str | None, Query()] = None,
    days: Annotated[str | None, Query()] = None,
) -> DateOut:
    value, count = _date_and_days_params(date, days)
    try:
        result = cal.add_working_days(value, count, _settings(request).holidays)
    except OverflowError:
        raise _overflow() from None
    return DateOut(date=result.isoformat())


@router.get("/working-days-between", response_model=WorkingDaysOut)
def working_days_between(
    request: Request,
    start: Annotated[str | None, Query()] = None,
    end: Annotated[str | None, Query()] = None,
) -> WorkingDaysOut:
    first, last = _start_end_params(start, end)
    if (last - first).days > MAX_SPAN_DAYS:
        raise ValidationFailed.single("end", f"end must be at most {MAX_SPAN_DAYS} days after start")
    return WorkingDaysOut(working_days=cal.working_days_between(first, last, _settings(request).holidays))
