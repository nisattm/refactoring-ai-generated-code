"""Response models of the calendar endpoints (section 5.1)."""

from __future__ import annotations

from pydantic import BaseModel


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
