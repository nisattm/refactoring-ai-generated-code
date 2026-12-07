"""Shifts and attendance (LIB-STF-18 to LIB-STF-33)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, ValidationFailed
from lms.core.timeutil import format_datetime
from lms.rooms.schemas import format_time
from lms.staff.common import audit, error, get_or_404, require_branch_active, require_ref
from lms.staff.models import COUNTING_STATUSES, LeaveRequest, Shift, StaffProfile
from lms.staff.rules import (
    AUTO_CHECK_OUT,
    CHECK_IN_EARLY,
    LATE_GRACE_MINUTES,
    MIN_REST,
    MINUTES_PER_HOUR,
    ONE_DAY,
    format_hours,
    minutes_of_day,
    time_problems,
    week_bounds,
)
from lms.staff.schedule import load_schedule


def get_shift_or_404(db: Session, shift_id: int) -> Shift:
    return get_or_404(db, Shift, shift_id, label="Shift", resource="shift")


def staff_name(db: Session, staff_id: int) -> str:
    stmt = (
        sa.select(User.full_name)
        .join(StaffProfile, StaffProfile.user_id == User.id)
        .where(StaffProfile.id == staff_id)
    )
    return db.scalar(stmt) or ""


def counting_shifts(
    db: Session, staff_id: int, first: datetime.date, last: datetime.date, *, exclude_id: int | None = None
) -> list[Shift]:
    stmt = sa.select(Shift).where(
        Shift.staff_id == staff_id, Shift.status.in_(COUNTING_STATUSES), Shift.date >= first, Shift.date <= last
    )
    if exclude_id is not None:
        stmt = stmt.where(Shift.id != exclude_id)
    return list(db.scalars(stmt.order_by(Shift.date, Shift.start_time, Shift.id)))


# --- checks of LIB-STF-19 ------------------------------------------------------------------------


def _check_branch_and_staff(profile: StaffProfile, branch: Branch) -> None:
    require_branch_active(branch, "branch_id")
    if not profile.is_active:
        raise error("STAFF_INACTIVE", "The staff profile is inactive")


def _check_opening_hours(
    db: Session,
    holidays: Container[datetime.date],
    branch: Branch,
    day: datetime.date,
    start: datetime.time,
    end: datetime.time,
) -> None:
    schedule = load_schedule(db, branch.id)
    kind = schedule.closed_kind(day, holidays)
    if kind is not None:
        raise error("BRANCH_NOT_OPEN", "The branch is not open on this date", reason=kind, date=day.isoformat())
    if start < schedule.opens_at or end > schedule.closes_at:
        raise error(
            "OUTSIDE_BRANCH_HOURS",
            "The shift is outside the opening hours of the branch",
            opens_at=format_time(schedule.opens_at),
            closes_at=format_time(schedule.closes_at),
        )


def _check_leave(db: Session, profile: StaffProfile, day: datetime.date) -> None:
    leave_id = db.scalar(
        sa.select(sa.func.min(LeaveRequest.id)).where(
            LeaveRequest.staff_id == profile.id,
            LeaveRequest.status == "approved",
            LeaveRequest.from_date <= day,
            LeaveRequest.to_date >= day,
        )
    )
    if leave_id is not None:
        raise error("STAFF_ON_LEAVE", "The staff member is on leave on this date", leave_id=leave_id)


def _check_overlap(around: list[Shift], day: datetime.date, start: datetime.time, end: datetime.time) -> None:
    overlapping = [s.id for s in around if s.date == day and s.start_time < end and start < s.end_time]
    if overlapping:
        raise error("SHIFT_OVERLAP", "The staff member has an overlapping shift", shift_id=min(overlapping))


def _check_rest(around: list[Shift], day: datetime.date, start: datetime.time, end: datetime.time) -> None:
    start_at = datetime.datetime.combine(day, start)
    end_at = datetime.datetime.combine(day, end)
    for other in around:
        if other.date == day:
            continue
        other_start = datetime.datetime.combine(other.date, other.start_time)
        other_end = datetime.datetime.combine(other.date, other.end_time)
        gap = start_at - other_end if other.date < day else other_start - end_at
        if gap < MIN_REST:
            raise error("REST_PERIOD_TOO_SHORT", "Less than 11 hours of rest between shifts", shift_id=other.id)


def _check_weekly_hours(
    db: Session,
    profile: StaffProfile,
    day: datetime.date,
    start: datetime.time,
    end: datetime.time,
    exclude_id: int | None,
) -> None:
    first, last = week_bounds(day)
    planned = sum(s.minutes for s in counting_shifts(db, profile.id, first, last, exclude_id=exclude_id))
    if planned + (minutes_of_day(end) - minutes_of_day(start)) > profile.weekly_hours * MINUTES_PER_HOUR:
        raise error(
            "WEEKLY_HOURS_EXCEEDED",
            "The weekly hours of the staff member are exceeded",
            planned_hours=format_hours(planned),
            limit=profile.weekly_hours,
        )


def check_shift(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    profile: StaffProfile,
    branch: Branch,
    day: datetime.date,
    start: datetime.time,
    end: datetime.time,
    *,
    exclude_id: int | None = None,
) -> None:
    """The nine checks of LIB-STF-19, in order."""
    _check_branch_and_staff(profile, branch)
    if day < now.date():
        raise error("SHIFT_IN_PAST", "The shift date is in the past")
    _check_opening_hours(db, holidays, branch, day, start, end)
    _check_leave(db, profile, day)
    around = counting_shifts(db, profile.id, day - ONE_DAY, day + ONE_DAY, exclude_id=exclude_id)
    _check_overlap(around, day, start, end)
    _check_rest(around, day, start, end)
    _check_weekly_hours(db, profile, day, start, end, exclude_id)


def _snapshot(shift: Shift) -> dict[str, Any]:
    return {
        "staff_id": shift.staff_id,
        "branch_id": shift.branch_id,
        "date": shift.date.isoformat(),
        "start_time": format_time(shift.start_time),
        "end_time": format_time(shift.end_time),
    }


def _add_shift(
    db: Session, staff_id: int, branch_id: int, day: datetime.date, start: datetime.time, end: datetime.time
) -> Shift:
    shift = Shift(staff_id=staff_id, branch_id=branch_id, date=day, start_time=start, end_time=end, status="planned")
    db.add(shift)
    db.flush()
    return shift


def create_shift(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    *,
    staff_id: int,
    branch_id: int,
    day: datetime.date,
    start: datetime.time,
    end: datetime.time,
) -> Shift:
    """LIB-STF-18, LIB-STF-19."""
    problems = time_problems(start, end)
    if problems:
        raise ValidationFailed(problems)
    profile = require_ref(db, StaffProfile, "staff_id", staff_id)
    branch = require_ref(db, Branch, "branch_id", branch_id)
    check_shift(db, now, holidays, profile, branch, day, start, end)
    shift = _add_shift(db, profile.id, branch.id, day, start, end)
    audit(db, now, actor.id, "shift_planned", "shift", shift.id, _snapshot(shift))
    return shift


def has_started(shift: Shift, now: datetime.datetime) -> bool:
    return shift.start_at <= now


def is_changeable(shift: Shift, now: datetime.datetime) -> bool:
    """A planned shift that has not started and has not been checked in."""
    return shift.status == "planned" and not has_started(shift, now) and shift.checked_in_at is None


def update_shift(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    shift: Shift,
    fields: dict[str, Any],
) -> Shift:
    """LIB-STF-22."""
    new = {
        "staff_id": fields.get("staff_id", shift.staff_id),
        "branch_id": fields.get("branch_id", shift.branch_id),
        "date": fields.get("date", shift.date),
        "start_time": fields.get("start_time", shift.start_time),
        "end_time": fields.get("end_time", shift.end_time),
    }
    problems = time_problems(new["start_time"], new["end_time"])
    if problems:
        raise ValidationFailed(problems)
    profile = require_ref(db, StaffProfile, "staff_id", new["staff_id"])
    branch = require_ref(db, Branch, "branch_id", new["branch_id"])
    if not is_changeable(shift, now):
        raise error("SHIFT_NOT_CHANGEABLE", "The shift cannot be changed", status=shift.status)
    check_shift(
        db, now, holidays, profile, branch, new["date"], new["start_time"], new["end_time"], exclude_id=shift.id
    )
    old = _snapshot(shift)
    for name, value in new.items():
        setattr(shift, name, value)
    audit(db, now, actor.id, "shift_updated", "shift", shift.id, changes(old, _snapshot(shift)))
    return shift


def cancel_shift(db: Session, now: datetime.datetime, actor_id: int | None, shift: Shift, reason: str) -> Shift:
    """Set a shift to ``cancelled`` with ``reason`` (LIB-STF-04, 11, 23, 39)."""
    shift.status = "cancelled"
    shift.cancel_reason = reason
    details = {"reason": reason, "staff_id": shift.staff_id, "date": shift.date.isoformat()}
    audit(db, now, actor_id, "shift_cancelled", "shift", shift.id, details)
    return shift


def cancel_by_request(db: Session, now: datetime.datetime, actor: User, shift: Shift) -> Shift:
    """LIB-STF-23."""
    if not is_changeable(shift, now):
        raise error("SHIFT_NOT_CHANGEABLE", "The shift cannot be cancelled", status=shift.status)
    return cancel_shift(db, now, actor.id, shift, "staff_request")


def planned_shifts(db: Session, *conditions: sa.ColumnElement[bool]) -> list[Shift]:
    stmt = (
        sa.select(Shift)
        .where(Shift.status == "planned", *conditions)
        .order_by(Shift.date, Shift.start_time, Shift.id)
    )
    return list(db.scalars(stmt))


def shift_list_stmt(
    *,
    staff_id: int | None = None,
    branch_id: int | None = None,
    status: str | None = None,
    first: datetime.date | None = None,
    last: datetime.date | None = None,
) -> sa.Select[tuple[Shift]]:
    """LIB-STF-24."""
    conditions: list[sa.ColumnElement[bool]] = []
    if staff_id is not None:
        conditions.append(Shift.staff_id == staff_id)
    if branch_id is not None:
        conditions.append(Shift.branch_id == branch_id)
    if status is not None:
        conditions.append(Shift.status == status)
    if first is not None:
        conditions.append(Shift.date >= first)
    if last is not None:
        conditions.append(Shift.date <= last)
    return sa.select(Shift).where(*conditions).order_by(Shift.date, Shift.start_time, Shift.id)


# --- copy a week -----------------------------------------------------------------------------------


def _week_copy_problems(
    from_week: datetime.date, to_week: datetime.date, today: datetime.date
) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    if from_week.weekday() != 0:
        problems.append({"field": "from_week", "problem": "from_week must be a Monday"})
    if to_week.weekday() != 0:
        problems.append({"field": "to_week", "problem": "to_week must be a Monday"})
    if to_week <= today:
        problems.append({"field": "to_week", "problem": "to_week must be after today"})
    if to_week <= from_week:
        problems.append({"field": "to_week", "problem": "to_week must be after from_week"})
    return problems


def _source_shifts(db: Session, branch_id: int, from_week: datetime.date) -> list[Shift]:
    stmt = (
        sa.select(Shift)
        .where(
            Shift.branch_id == branch_id,
            Shift.status.in_(COUNTING_STATUSES),
            Shift.date >= from_week,
            Shift.date <= week_bounds(from_week)[1],
        )
        .order_by(Shift.date, Shift.start_time, Shift.id)
    )
    return list(db.scalars(stmt))


def copy_week(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    *,
    branch_id: int,
    from_week: datetime.date,
    to_week: datetime.date,
) -> tuple[int, list[dict[str, Any]]]:
    """LIB-STF-25."""
    problems = _week_copy_problems(from_week, to_week, now.date())
    if problems:
        raise ValidationFailed(problems)
    branch = require_ref(db, Branch, "branch_id", branch_id)

    offset = to_week - from_week
    created = 0
    skipped: list[dict[str, Any]] = []
    for source in _source_shifts(db, branch.id, from_week):
        profile = db.get(StaffProfile, source.staff_id)
        assert profile is not None
        day = source.date + offset
        try:
            check_shift(db, now, holidays, profile, branch, day, source.start_time, source.end_time)
        except Conflict as exc:
            skipped.append({"source_shift_id": source.id, "error_code": exc.code})
            continue
        _add_shift(db, profile.id, branch.id, day, source.start_time, source.end_time)
        created += 1
    details = {
        "branch_id": branch.id,
        "from_week": from_week.isoformat(),
        "to_week": to_week.isoformat(),
        "created": created,
        "skipped": len(skipped),
    }
    audit(db, now, actor.id, "shifts_copied", "shift", None, details)
    return created, skipped


# --- attendance --------------------------------------------------------------------------------------


def _worked_minutes(shift: Shift, until: datetime.datetime) -> int:
    assert shift.checked_in_at is not None
    begin = max(shift.checked_in_at, shift.start_at)
    return max(int((min(until, shift.end_at) - begin).total_seconds() // 60), 0)


def _late_minutes(now: datetime.datetime, shift: Shift) -> int:
    """Minutes after the start of the shift; 0 within the grace period."""
    late = now - shift.start_at
    if late > datetime.timedelta(minutes=LATE_GRACE_MINUTES):
        return int(late.total_seconds() // 60)
    return 0


def check_in(db: Session, now: datetime.datetime, actor: User, shift: Shift) -> Shift:
    """LIB-STF-29, LIB-STF-30."""
    if shift.status != "planned" or shift.checked_in_at is not None:
        raise error("SHIFT_NOT_CHANGEABLE", "The shift cannot be checked in", status=shift.status)
    earliest = shift.start_at - CHECK_IN_EARLY
    if now < earliest:
        raise error("CHECK_IN_TOO_EARLY", "Check-in is not open yet", opens_at=format_datetime(earliest))
    if now >= shift.end_at:
        raise error("SHIFT_OVER", "The shift is over")
    shift.checked_in_at = now
    shift.late_minutes = _late_minutes(now, shift)
    audit(db, now, actor.id, "shift_checked_in", "shift", shift.id, {"late_minutes": shift.late_minutes})
    return shift


def check_out(db: Session, now: datetime.datetime, actor: User, shift: Shift) -> Shift:
    """LIB-STF-31."""
    if shift.status != "planned":
        raise error("SHIFT_NOT_CHANGEABLE", "The shift cannot be checked out", status=shift.status)
    if shift.checked_in_at is None:
        raise error("NOT_CHECKED_IN", "The shift has not been checked in")
    shift.checked_out_at = now
    shift.status = "completed"
    shift.worked_minutes = _worked_minutes(shift, now)
    audit(db, now, actor.id, "shift_checked_out", "shift", shift.id, {"worked_minutes": shift.worked_minutes})
    return shift


def _mark_missed(shift: Shift, now: datetime.datetime) -> bool:
    """Mark a never checked-in shift that is over as ``missed``; whether it was marked."""
    if shift.end_at < now:
        shift.status = "missed"
        return True
    return False


def _auto_check_out(shift: Shift) -> None:
    shift.status = "completed"
    shift.checked_out_at = shift.end_at + AUTO_CHECK_OUT
    shift.worked_minutes = _worked_minutes(shift, shift.end_at)


def process(db: Session, now: datetime.datetime, actor: User) -> tuple[int, int]:
    """LIB-STF-32."""
    missed = auto = 0
    for shift in planned_shifts(db, Shift.date <= now.date()):
        if shift.checked_in_at is None:
            if _mark_missed(shift, now):
                missed += 1
        elif shift.end_at + AUTO_CHECK_OUT < now:
            _auto_check_out(shift)
            auto += 1
    audit(db, now, actor.id, "staff_processed", "staff", None, {"missed": missed, "auto_checked_out": auto})
    return missed, auto


def in_progress_shift_exists(db: Session, staff_id: int) -> bool:
    """LIB-STF-48: a checked-in shift that is not checked out."""
    stmt = (
        sa.select(Shift.id)
        .where(Shift.staff_id == staff_id, Shift.status == "planned", Shift.checked_in_at.is_not(None))
        .limit(1)
    )
    return db.scalar(stmt) is not None
