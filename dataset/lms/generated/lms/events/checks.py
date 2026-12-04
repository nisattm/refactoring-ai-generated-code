"""Validation and availability checks for events (LIB-EVT-01 to LIB-EVT-03)."""

from __future__ import annotations

import datetime
from collections.abc import Container

from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.clock import LOCAL_TZ
from lms.events import queries
from lms.events.errors import rule_violation as _error
from lms.events.models import Event
from lms.events.rules import MAX_DURATION_MINUTES, MIN_DURATION_MINUTES
from lms.rooms.models import Room
from lms.rooms.queries import active_bookings_of_room
from lms.rooms.schemas import format_time, minutes_of
from lms.staff.models import StaffProfile
from lms.staff.schedule import load_schedule

# --- 422 checks -----------------------------------------------------------------------------------------


def _duration_problems(start: datetime.time, end: datetime.time) -> list[dict[str, str]]:
    if start >= end:
        return [{"field": "end_time", "problem": "end_time must be after start_time"}]
    if not MIN_DURATION_MINUTES <= minutes_of(end) - minutes_of(start) <= MAX_DURATION_MINUTES:
        return [{"field": "end_time", "problem": "an event must last 1 to 4 hours"}]
    return []


def _room_problems(room_id: int, room: Room | None, branch_id: int, capacity: int) -> list[dict[str, str]]:
    if room is None:
        return [{"field": "room_id", "problem": f"room {room_id} does not exist"}]
    if room.kind != "group" or room.branch_id != branch_id:
        return [{"field": "room_id", "problem": "room_id must be a group room of the event's branch"}]
    if capacity > room.capacity:
        return [{"field": "capacity", "problem": f"capacity must not exceed the room capacity {room.capacity}"}]
    return []


def shape_problems(
    db: Session,
    *,
    branch_id: int,
    room_id: int | None,
    staff_id: int,
    start: datetime.time,
    end: datetime.time,
    capacity: int,
    check_room: bool = True,
    check_staff: bool = True,
) -> tuple[list[dict[str, str]], Room | None, StaffProfile | None]:
    """The request-level rules of 28.1 that need the database: unknown ``room_id`` / ``staff_id``, a room that is
    not a ``group`` room of the branch, a capacity above the room's, and the 1 to 4 hour duration.

    The room and the staff profile are looked up in any case; ``check_room`` / ``check_staff`` only say whether
    problems with them are reported."""
    problems = _duration_problems(start, end)
    room = db.get(Room, room_id) if room_id is not None else None
    if room_id is not None and check_room:
        problems.extend(_room_problems(room_id, room, branch_id, capacity))
    staff = db.get(StaffProfile, staff_id)
    if staff is None and check_staff:
        problems.append({"field": "staff_id", "problem": f"staff {staff_id} does not exist"})
    return problems, room, staff


# --- LIB-EVT-02 -----------------------------------------------------------------------------------------


def _check_room_free(
    db: Session,
    now: datetime.datetime,
    room: Room,
    day: datetime.date,
    start: datetime.time,
    end: datetime.time,
    exclude_id: int | None,
) -> None:
    if not room.is_active:
        raise _error("ROOM_INACTIVE", "The room is inactive", id=room.id)
    for booking in active_bookings_of_room(db, room.id, day, now):
        if queries.overlaps(start, end, booking.start_time, booking.end_time):
            raise _error("ROOM_NOT_AVAILABLE", "The room is booked", booking_id=booking.id)
    others = queries.events_using_room(
        db, room.id, day, statuses=("draft", "published", "completed"), exclude_id=exclude_id
    )
    for other in others:
        if queries.overlaps(start, end, other.start_time, other.end_time):
            raise _error("ROOM_NOT_AVAILABLE", "The room is used by another event", event_id=other.id)


def check_event(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    branch: Branch,
    room: Room | None,
    staff: StaffProfile,
    day: datetime.date,
    start: datetime.time,
    end: datetime.time,
    *,
    exclude_id: int | None = None,
) -> None:
    """The seven checks of LIB-EVT-02, in order."""
    if not branch.is_active:
        raise _error("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", field="branch_id", id=branch.id)
    if datetime.datetime.combine(day, start, LOCAL_TZ) <= now:
        raise _error("EVENT_IN_PAST", "The event does not start in the future")
    schedule = load_schedule(db, branch.id)
    reason = schedule.closed_reason(day, holidays)
    if reason is not None:
        raise _error(
            "BRANCH_NOT_OPEN", "The branch is not open on this date", reason=reason.split(":")[0], date=day.isoformat()
        )
    outside = start < schedule.opens_at or end > schedule.closes_at
    if room is not None and (start < room.opens_at or end > room.closes_at):
        outside = True
    if outside:
        raise _error(
            "OUTSIDE_BRANCH_HOURS",
            "The event is outside the opening hours",
            opens_at=format_time(schedule.opens_at),
            closes_at=format_time(schedule.closes_at),
        )
    if room is not None:
        _check_room_free(db, now, room, day, start, end, exclude_id)
    if not staff.is_active:
        raise _error("STAFF_INACTIVE", "The staff profile is inactive")


def check_on_shift(db: Session, event: Event) -> None:
    """LIB-EVT-03 (9)."""
    if not queries.staff_covered(db, event):
        raise _error(
            "STAFF_NOT_ON_SHIFT", "The responsible staff member has no shift covering the event", staff_id=event.staff_id
        )
