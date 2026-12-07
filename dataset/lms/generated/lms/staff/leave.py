"""Leave requests and the leave balance (LIB-STF-34 to LIB-STF-42)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.calendar import is_working_day
from lms.core.errors import ValidationFailed
from lms.staff import shifts
from lms.staff.common import audit, error, get_or_404, own_profile
from lms.staff.models import OPEN_LEAVE_STATUSES, LeaveRequest, Shift, StaffProfile
from lms.staff.rules import (
    MAX_LEAVE_DAYS,
    SICK_AUTO_APPROVE_DAYS,
    SICK_BACKDATE_DAYS,
    each_day,
    entitled_days,
    year_bounds,
)


def get_leave_or_404(db: Session, leave_id: int) -> LeaveRequest:
    return get_or_404(db, LeaveRequest, leave_id, label="Leave request", resource="leave_request")


def working_days(first: datetime.date, last: datetime.date, holidays: Container[datetime.date]) -> int:
    """Working days from ``first`` to ``last``, both included (LIB-COM-05)."""
    return sum(1 for day in each_day(first, last) if is_working_day(day, holidays))


def days_in_year(leave: LeaveRequest, year: int, holidays: Container[datetime.date]) -> int:
    """Working days of the request that fall into the calendar ``year``."""
    first, last = year_bounds(year)
    lo, hi = max(leave.from_date, first), min(leave.to_date, last)
    return working_days(lo, hi, holidays) if lo <= hi else 0


# --- balance ---------------------------------------------------------------------------------------


def _annual_days(
    db: Session,
    staff_id: int,
    status: str,
    year: int,
    holidays: Container[datetime.date],
    *,
    exclude_id: int | None = None,
) -> int:
    first, last = year_bounds(year)
    stmt = sa.select(LeaveRequest).where(
        LeaveRequest.staff_id == staff_id,
        LeaveRequest.kind == "annual",
        LeaveRequest.status == status,
        LeaveRequest.from_date <= last,
        LeaveRequest.to_date >= first,
    )
    if exclude_id is not None:
        stmt = stmt.where(LeaveRequest.id != exclude_id)
    return sum(days_in_year(leave, year, holidays) for leave in db.scalars(stmt))


def balance(db: Session, profile: StaffProfile, year: int, holidays: Container[datetime.date]) -> dict[str, int]:
    entitled = entitled_days(profile, year)
    used = _annual_days(db, profile.id, "approved", year, holidays)
    pending = _annual_days(db, profile.id, "pending", year, holidays)
    return {
        "staff_id": profile.id,
        "year": year,
        "entitled": entitled,
        "used": used,
        "pending": pending,
        "remaining": entitled - used - pending,
    }


def _remaining_days(
    db: Session,
    profile: StaffProfile,
    year: int,
    holidays: Container[datetime.date],
    *,
    exclude_id: int | None = None,
) -> int:
    """Entitled days of ``year`` minus approved and pending annual days."""
    used = _annual_days(db, profile.id, "approved", year, holidays, exclude_id=exclude_id)
    pending = _annual_days(db, profile.id, "pending", year, holidays, exclude_id=exclude_id)
    return entitled_days(profile, year) - used - pending


def _check_balance(
    db: Session,
    profile: StaffProfile,
    leave_kind: str,
    first: datetime.date,
    last: datetime.date,
    holidays: Container[datetime.date],
    *,
    exclude_id: int | None = None,
) -> None:
    """``LEAVE_BALANCE_EXCEEDED`` for an annual leave that needs more than the remaining days of a year it touches."""
    if leave_kind != "annual":
        return
    for year in range(first.year, last.year + 1):
        year_first, year_last = year_bounds(year)
        needed = working_days(max(first, year_first), min(last, year_last), holidays)
        remaining = _remaining_days(db, profile, year, holidays, exclude_id=exclude_id)
        if needed > remaining:
            raise error("LEAVE_BALANCE_EXCEEDED", "The annual leave balance is exceeded", remaining=remaining)


# --- request, decide, cancel ---------------------------------------------------------------------------


def cancel_shifts_of_leave(
    db: Session, now: datetime.datetime, actor_id: int | None, leave: LeaveRequest
) -> list[int]:
    """LIB-STF-39."""
    found = shifts.planned_shifts(
        db, Shift.staff_id == leave.staff_id, Shift.date >= leave.from_date, Shift.date <= leave.to_date
    )
    for shift in found:
        shifts.cancel_shift(db, now, actor_id, shift, "leave")
    return [s.id for s in found]


def _range_problems(from_date: datetime.date, to_date: datetime.date) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    if from_date > to_date:
        problems.append({"field": "to_date", "problem": "to_date must not be before from_date"})
    elif (to_date - from_date).days + 1 > MAX_LEAVE_DAYS:
        problems.append({"field": "to_date", "problem": "a leave request covers at most 30 calendar days"})
    return problems


def _check_new_leave(
    db: Session,
    profile: StaffProfile,
    kind: str,
    from_date: datetime.date,
    to_date: datetime.date,
    today: datetime.date,
    holidays: Container[datetime.date],
) -> int:
    """The checks of a new request after the profile lookup; returns its working days."""
    if not profile.is_active:
        raise error("STAFF_INACTIVE", "The staff profile is inactive")
    earliest = today - datetime.timedelta(days=SICK_BACKDATE_DAYS) if kind == "sick" else today
    if from_date < earliest:
        raise error("LEAVE_IN_PAST", "The leave starts too far in the past")
    days = working_days(from_date, to_date, holidays)
    if days == 0:
        raise error("NO_WORKING_DAYS", "The leave contains no working days")
    overlap = db.scalar(
        sa.select(sa.func.min(LeaveRequest.id)).where(
            LeaveRequest.staff_id == profile.id,
            LeaveRequest.status.in_(OPEN_LEAVE_STATUSES),
            LeaveRequest.from_date <= to_date,
            LeaveRequest.to_date >= from_date,
        )
    )
    if overlap is not None:
        raise error("LEAVE_OVERLAP", "The leave overlaps another request", leave_id=overlap)
    _check_balance(db, profile, kind, from_date, to_date, holidays)
    return days


def _audit_requested(
    db: Session, now: datetime.datetime, actor: User, profile: StaffProfile, leave: LeaveRequest
) -> None:
    details = {
        "staff_id": profile.id,
        "kind": leave.kind,
        "from_date": leave.from_date.isoformat(),
        "to_date": leave.to_date.isoformat(),
        "days": leave.days,
        "status": leave.status,
    }
    audit(db, now, actor.id, "leave_requested", "leave_request", leave.id, details)


def request_leave(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    *,
    kind: str,
    from_date: datetime.date,
    to_date: datetime.date,
    note: str,
) -> tuple[LeaveRequest, list[int]]:
    """LIB-STF-34, LIB-STF-35, LIB-STF-42."""
    problems = _range_problems(from_date, to_date)
    if problems:
        raise ValidationFailed(problems)

    profile = own_profile(db, actor)
    days = _check_new_leave(db, profile, kind, from_date, to_date, now.date(), holidays)

    leave = LeaveRequest(
        staff_id=profile.id,
        kind=kind,
        from_date=from_date,
        to_date=to_date,
        days=days,
        note=note,
        status="pending",
        created_at=now,
    )
    auto = kind == "sick" and days <= SICK_AUTO_APPROVE_DAYS
    if auto:
        leave.status = "approved"
        leave.decided_at = now
    db.add(leave)
    db.flush()
    _audit_requested(db, now, actor, profile, leave)
    cancelled = cancel_shifts_of_leave(db, now, actor.id, leave) if auto else []
    return leave, cancelled


def _apply_decision(leave: LeaveRequest, actor: User, now: datetime.datetime, approve: bool, note: str | None) -> str:
    """Store the decision on the request; returns the audit event."""
    status, event = ("approved", "leave_approved") if approve else ("rejected", "leave_rejected")
    leave.status = status
    leave.decided_by = actor.id
    leave.decided_at = now
    leave.decision_note = note
    return event


def decide(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    leave: LeaveRequest,
    *,
    approve: bool,
    note: str | None,
    own_staff_id: int | None,
) -> tuple[LeaveRequest, list[int]]:
    """LIB-STF-38, LIB-STF-39."""
    if leave.status != "pending":
        raise error("LEAVE_NOT_PENDING", "The leave request is not pending", status=leave.status)
    if own_staff_id is not None and leave.staff_id == own_staff_id:
        raise error("OWN_LEAVE", "An admin cannot decide on their own leave")
    if approve:
        profile = db.get(StaffProfile, leave.staff_id)
        assert profile is not None
        _check_balance(db, profile, leave.kind, leave.from_date, leave.to_date, holidays, exclude_id=leave.id)
    event = _apply_decision(leave, actor, now, approve, note)
    audit(db, now, actor.id, event, "leave_request", leave.id, {"staff_id": leave.staff_id, "note": note})
    cancelled = cancel_shifts_of_leave(db, now, actor.id, leave) if approve else []
    return leave, cancelled


def mark_cancelled(db: Session, now: datetime.datetime, actor_id: int | None, leave: LeaveRequest) -> LeaveRequest:
    leave.status = "cancelled"
    audit(db, now, actor_id, "leave_cancelled", "leave_request", leave.id, {"staff_id": leave.staff_id})
    return leave


def _may_cancel(leave: LeaveRequest, actor: User, is_owner: bool, today: datetime.date) -> bool:
    """The owner may cancel a pending request; an admin a pending or approved one that starts later."""
    if is_owner and leave.status == "pending":
        return True
    return actor.role == "admin" and leave.status in OPEN_LEAVE_STATUSES and leave.from_date > today


def cancel(
    db: Session, now: datetime.datetime, actor: User, leave: LeaveRequest, *, is_owner: bool
) -> LeaveRequest:
    """LIB-STF-41: the owner cancels a pending request; an admin a pending or approved one that starts later."""
    if not _may_cancel(leave, actor, is_owner, now.date()):
        raise error("LEAVE_NOT_CANCELLABLE", "The leave request cannot be cancelled", status=leave.status)
    return mark_cancelled(db, now, actor.id, leave)


def pending_requests(db: Session, staff_id: int) -> list[LeaveRequest]:
    """The pending leave requests of a staff member, by id."""
    stmt = (
        sa.select(LeaveRequest)
        .where(LeaveRequest.staff_id == staff_id, LeaveRequest.status == "pending")
        .order_by(LeaveRequest.id)
    )
    return list(db.scalars(stmt))


def leave_list_stmt(
    *,
    staff_id: int | None = None,
    status: str | None = None,
    kind: str | None = None,
    year: int | None = None,
) -> sa.Select[tuple[LeaveRequest]]:
    """LIB-STF-37."""
    conditions: list[sa.ColumnElement[bool]] = []
    if staff_id is not None:
        conditions.append(LeaveRequest.staff_id == staff_id)
    if status is not None:
        conditions.append(LeaveRequest.status == status)
    if kind is not None:
        conditions.append(LeaveRequest.kind == kind)
    if year is not None:
        first, last = year_bounds(year)
        conditions.extend([LeaveRequest.from_date <= last, LeaveRequest.to_date >= first])
    return sa.select(LeaveRequest).where(*conditions).order_by(LeaveRequest.from_date, LeaveRequest.id)
