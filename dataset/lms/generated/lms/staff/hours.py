"""Opening hours, closures and open days (LIB-STF-07 to LIB-STF-14)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.calendar import is_working_day
from lms.core.clock import LOCAL_TZ
from lms.core.errors import Conflict, ValidationFailed
from lms.equipment.inventory import cancel_reservation as cancel_equipment_reservation
from lms.equipment.models import EquipmentReservation
from lms.events.events import cancel_for_closure as cancel_events_for_closure
from lms.rooms.lifecycle import cancel_booking
from lms.rooms.models import Room, RoomBooking
from lms.rooms.schemas import format_time
from lms.staff import shifts
from lms.staff.common import audit, require_branch_active
from lms.staff.models import COUNTING_STATUSES, BranchHours, Closure, Shift
from lms.staff.rules import MAX_OPEN_DAYS as MAX_OPEN_DAYS
from lms.staff.rules import ONE_DAY, each_day, hours_problems
from lms.staff.schedule import effective_hours, has_closure_on, hours_of, load_schedule
from lms.staff.schemas import ClosureCreatedOut, ClosureOut, HoursOut, OpenDayOut


def hours_out(db: Session, branch_id: int) -> HoursOut:
    """LIB-STF-07: a branch without a record has the default values."""
    opens, closes, min_staff = effective_hours(hours_of(db, branch_id))
    return HoursOut(
        branch_id=branch_id, opens_at=format_time(opens), closes_at=format_time(closes), min_staff=min_staff
    )


def _shifts_outside_hours(
    db: Session, branch_id: int, today: datetime.date, opens_at: datetime.time, closes_at: datetime.time
) -> list[int]:
    """Ids of the later counting shifts of the branch that do not fit into the given hours."""
    stmt = (
        sa.select(Shift)
        .where(Shift.branch_id == branch_id, Shift.status.in_(COUNTING_STATUSES), Shift.date > today)
        .order_by(Shift.id)
    )
    return [s.id for s in db.scalars(stmt) if s.start_time < opens_at or s.end_time > closes_at]


def _display(values: dict[str, Any]) -> dict[str, Any]:
    """The values with ``datetime.time`` entries formatted for the audit log."""
    return {k: format_time(v) if isinstance(v, datetime.time) else v for k, v in values.items()}


def set_hours(
    db: Session,
    now: datetime.datetime,
    actor: User,
    branch: Branch,
    opens_at: datetime.time,
    closes_at: datetime.time,
    min_staff: int,
) -> HoursOut:
    """LIB-STF-08."""
    problems = hours_problems(opens_at, closes_at, min_staff)
    if problems:
        raise ValidationFailed(problems)
    outside = _shifts_outside_hours(db, branch.id, now.date(), opens_at, closes_at)
    if outside:
        raise Conflict(
            "Planned shifts would be outside the new opening hours",
            code="SHIFTS_OUTSIDE_HOURS",
            details={"shift_ids": outside},
        )
    current = hours_of(db, branch.id)
    old_opens, old_closes, old_min_staff = effective_hours(current)
    old = {"opens_at": old_opens, "closes_at": old_closes, "min_staff": old_min_staff}
    if current is None:
        current = BranchHours(branch_id=branch.id)
        db.add(current)
    current.opens_at, current.closes_at, current.min_staff = opens_at, closes_at, min_staff
    new = {"opens_at": opens_at, "closes_at": closes_at, "min_staff": min_staff}
    diff = changes(_display(old), _display(new))
    db.flush()
    audit(db, now, actor.id, "branch_hours_updated", "branch_hours", branch.id, diff)
    return hours_out(db, branch.id)


# --- closures ----------------------------------------------------------------------------------------


def closure_out(closure: Closure) -> ClosureOut:
    return ClosureOut(
        id=closure.id,
        branch_id=closure.branch_id,
        date=closure.date,
        reason=closure.reason,
        created_by=closure.created_by,
    )


def _cancel_shifts(db: Session, now: datetime.datetime, actor: User, branch_id: int, day: datetime.date) -> int:
    found = shifts.planned_shifts(db, Shift.branch_id == branch_id, Shift.date == day)
    for shift in found:
        shifts.cancel_shift(db, now, actor.id, shift, "branch_closed")
    return len(found)


def _cancel_room_bookings(
    db: Session, now: datetime.datetime, actor: User, branch_id: int, day: datetime.date
) -> int:
    bookings = list(
        db.scalars(
            sa.select(RoomBooking)
            .join(Room, Room.id == RoomBooking.room_id)
            .where(Room.branch_id == branch_id, RoomBooking.date == day, RoomBooking.status == "booked")
            .order_by(RoomBooking.start_time, RoomBooking.id)
        )
    )
    for booking in bookings:
        cancel_booking(db, now, actor.id, booking, "branch_closed")
    return len(bookings)


def _cancel_equipment_reservations(
    db: Session, now: datetime.datetime, actor: User, branch_id: int, day: datetime.date
) -> int:
    start = datetime.datetime.combine(day, datetime.time.min, LOCAL_TZ)
    reservations = list(
        db.scalars(
            sa.select(EquipmentReservation)
            .where(
                EquipmentReservation.branch_id == branch_id,
                EquipmentReservation.status == "booked",
                EquipmentReservation.starts_at >= start,
                EquipmentReservation.starts_at < start + ONE_DAY,
            )
            .order_by(EquipmentReservation.starts_at, EquipmentReservation.id)
        )
    )
    for reservation in reservations:
        cancel_equipment_reservation(db, now, actor.id, reservation, "branch_closed")
    return len(reservations)


def add_closure(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    branch: Branch,
    day: datetime.date,
    reason: str,
) -> ClosureCreatedOut:
    """LIB-STF-10, LIB-STF-11."""
    require_branch_active(branch, "branch_id")
    if day <= now.date():
        raise ValidationFailed.single("date", "date must be after today")
    if not is_working_day(day, holidays):
        raise Conflict("The date is not a working day", code="NOT_A_WORKING_DAY", details={"date": day.isoformat()})
    if has_closure_on(db, branch.id, day):
        raise Conflict("The branch already has a closure on this date", details={"field": "date"})
    closure = Closure(branch_id=branch.id, date=day, reason=reason, created_by=actor.id)
    db.add(closure)
    db.flush()
    details = {"branch_id": branch.id, "date": day.isoformat(), "reason": reason}
    audit(db, now, actor.id, "branch_closure_added", "closure", closure.id, details)

    cancelled_shifts = _cancel_shifts(db, now, actor, branch.id, day)
    cancelled_room_bookings = _cancel_room_bookings(db, now, actor, branch.id, day)
    cancelled_equipment_reservations = _cancel_equipment_reservations(db, now, actor, branch.id, day)
    cancelled_events = cancel_events_for_closure(db, now, actor, branch.id, day)  # LIB-EVT-12

    return ClosureCreatedOut(
        **closure_out(closure).model_dump(),
        cancelled_shifts=cancelled_shifts,
        cancelled_room_bookings=cancelled_room_bookings,
        cancelled_equipment_reservations=cancelled_equipment_reservations,
        cancelled_events=cancelled_events,
    )


def remove_closure(db: Session, now: datetime.datetime, actor: User, closure: Closure) -> None:
    """LIB-STF-12."""
    if closure.date <= now.date():
        raise Conflict("A closure in the past or today cannot be removed", code="CLOSURE_IN_PAST")
    details: dict[str, Any] = {
        "branch_id": closure.branch_id,
        "date": closure.date.isoformat(),
        "reason": closure.reason,
    }
    entity_id = closure.id
    db.delete(closure)
    audit(db, now, actor.id, "branch_closure_removed", "closure", entity_id, details)


def closure_list_stmt(
    *,
    branch_id: int | None = None,
    first: datetime.date | None = None,
    last: datetime.date | None = None,
) -> sa.Select[tuple[Closure]]:
    """LIB-STF-13."""
    conditions: list[sa.ColumnElement[bool]] = []
    if branch_id is not None:
        conditions.append(Closure.branch_id == branch_id)
    if first is not None:
        conditions.append(Closure.date >= first)
    if last is not None:
        conditions.append(Closure.date <= last)
    return sa.select(Closure).where(*conditions).order_by(Closure.date, Closure.branch_id, Closure.id)


def open_days(
    db: Session,
    holidays: Container[datetime.date],
    branch_id: int,
    first: datetime.date,
    last: datetime.date,
) -> list[OpenDayOut]:
    """LIB-STF-14."""
    schedule = load_schedule(db, branch_id)
    days: list[OpenDayOut] = []
    for day in each_day(first, last):
        reason = schedule.closed_reason(day, holidays)
        is_open = reason is None
        days.append(
            OpenDayOut(
                date=day,
                open=is_open,
                reason=reason,
                opens_at=format_time(schedule.opens_at) if is_open else None,
                closes_at=format_time(schedule.closes_at) if is_open else None,
            )
        )
    return days
