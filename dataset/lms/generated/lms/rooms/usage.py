"""Room usage report (LIB-ROOM-44) and the room figures of the member summary (LIB-ROOM-40)."""

from __future__ import annotations

import dataclasses
import datetime
from collections import defaultdict
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.calendar import is_working_day
from lms.rooms.models import RoomBooking
from lms.rooms.queries import _upcoming_active, bans_in_force, involving, quota_minutes
from lms.rooms.rooms import filter_rooms
from lms.rooms.rules import (
    BOOKED_STATUSES,
    USED_STATUSES,
    format_hours,
    format_tenths,
    minutes_between,
    week_bounds,
)
from lms.rooms.schemas import RoomSummaryOut, RoomUsageOut


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> RoomSummaryOut:
    today = now.date()
    upcoming = _upcoming_active(db, now, involving([member_id]))
    bans = bans_in_force(db, member_id, today)
    first, last = week_bounds(today)
    minutes = quota_minutes(db, member_id, first, last)
    return RoomSummaryOut(
        upcoming_bookings=upcoming,
        banned_until=max(b.ends_on for b in bans).isoformat() if bans else None,
        hours_this_week=format_hours(minutes),
    )


def _percent(used: int, open_: int) -> str:
    if open_ == 0:
        return "0.0"
    return format_tenths(Decimal(used) * 100 / Decimal(open_))


@dataclasses.dataclass
class _RoomFigures:
    """The booking figures of one room in the reported period."""

    booked: int = 0
    used: int = 0
    no_shows: int = 0
    late: int = 0


def _working_days(first: datetime.date, last: datetime.date, holidays: Container[datetime.date]) -> int:
    days = (first + datetime.timedelta(days=offset) for offset in range((last - first).days + 1))
    return sum(1 for day in days if is_working_day(day, holidays))


def _booking_minutes(db: Session, first: datetime.date, last: datetime.date) -> dict[int, _RoomFigures]:
    """Minutes and counts per room of the bookings dated in ``first``..``last``."""
    figures: dict[int, _RoomFigures] = defaultdict(_RoomFigures)
    bookings = db.scalars(sa.select(RoomBooking).where(RoomBooking.date >= first, RoomBooking.date <= last))
    for booking in bookings:
        room_figures = figures[booking.room_id]
        if booking.status in BOOKED_STATUSES:
            room_figures.booked += booking.duration_minutes
        if booking.status in USED_STATUSES:
            room_figures.used += booking.duration_minutes
        if booking.status == "no_show":
            room_figures.no_shows += 1
        if booking.status == "cancelled" and booking.late_cancellation:
            room_figures.late += 1
    return figures


def room_usage(
    db: Session,
    first: datetime.date,
    last: datetime.date,
    holidays: Container[datetime.date],
    *,
    branch_id: int | None = None,
    kind: str | None = None,
) -> list[RoomUsageOut]:
    """One item per room, ordered by branch and code."""
    rooms = filter_rooms(db, branch_id=branch_id, kind=kind)
    working_days = _working_days(first, last, holidays)
    figures = _booking_minutes(db, first, last)

    items = []
    for room in rooms:
        open_minutes = working_days * minutes_between(room.opens_at, room.closes_at)
        room_figures = figures[room.id]
        items.append(
            RoomUsageOut(
                room_id=room.id,
                room_code=room.code,
                branch_id=room.branch_id,
                open_hours=format_hours(open_minutes),
                booked_hours=format_hours(room_figures.booked),
                used_hours=format_hours(room_figures.used),
                no_shows=room_figures.no_shows,
                late_cancellations=room_figures.late,
                utilization=_percent(room_figures.used, open_minutes),
            )
        )
    return items
