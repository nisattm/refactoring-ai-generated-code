"""Calendar endpoints (section 5.1). Public: no authentication."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, TypeVar

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from lms.api.common import Params, settings_of
from lms.core import calendar as cal
from lms.core.errors import ValidationFailed
from lms.core.holidays import holiday_name

router = APIRouter(prefix="/calendar", tags=["calendar"])

T = TypeVar("T")

#: Bounds of the ``year`` parameter of the holiday list.
MIN_HOLIDAY_YEAR = 1900
MAX_HOLIDAY_YEAR = 2100

#: Bounds of the ``days`` parameter of ``add-working-days``.
MIN_WORKING_DAYS = 1
MAX_WORKING_DAYS = 365

#: Longest span between ``start`` and ``end`` of ``working-days-between``, in days.
MAX_WORKING_DAYS_SPAN = 3660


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


def _safe(compute: Callable[..., T], *args: Any) -> T:
    """Call ``compute``; a date that leaves the supported range is a validation problem (422)."""
    try:
        return compute(*args)
    except OverflowError:
        raise ValidationFailed.single("date", "date is outside the supported range") from None


@router.get("/holidays", response_model=HolidaysOut)
def holidays(request: Request, year: Annotated[str | None, Query()] = None) -> HolidaysOut:
    p = Params()
    value = p.check(p.integer("year", year, MIN_HOLIDAY_YEAR, MAX_HOLIDAY_YEAR))
    days = sorted(d for d in settings_of(request).holidays if d.year == value)
    return HolidaysOut(year=value, holidays=[HolidayOut(date=d.isoformat(), name=holiday_name(d)) for d in days])


@router.get("/days/{date}", response_model=DayOut)
def day_info(request: Request, date: str) -> DayOut:
    p = Params()
    value = p.check(p.date("date", date))
    reason = cal.day_reason(value, settings_of(request).holidays)
    return DayOut(date=value.isoformat(), working_day=reason is None, reason=reason)


@router.get("/next-working-day", response_model=DateOut)
def next_working_day(request: Request, date: Annotated[str | None, Query()] = None) -> DateOut:
    p = Params()
    value = p.check(p.date("date", date))
    result = _safe(cal.next_working_day, value, settings_of(request).holidays)
    return DateOut(date=result.isoformat())


@router.get("/add-working-days", response_model=DateOut)
def add_working_days(
    request: Request,
    date: Annotated[str | None, Query()] = None,
    days: Annotated[str | None, Query()] = None,
) -> DateOut:
    p = Params()
    value, count = p.check(p.date("date", date), p.integer("days", days, MIN_WORKING_DAYS, MAX_WORKING_DAYS))
    result = _safe(cal.add_working_days, value, count, settings_of(request).holidays)
    return DateOut(date=result.isoformat())


@router.get("/working-days-between", response_model=WorkingDaysOut)
def working_days_between(
    request: Request,
    start: Annotated[str | None, Query()] = None,
    end: Annotated[str | None, Query()] = None,
) -> WorkingDaysOut:
    p = Params()
    first, last = p.check(p.date("start", start), p.date("end", end))
    if (last - first).days > MAX_WORKING_DAYS_SPAN:
        raise ValidationFailed.single("end", f"end must be at most {MAX_WORKING_DAYS_SPAN} days after start")
    return WorkingDaysOut(working_days=cal.working_days_between(first, last, settings_of(request).holidays))
