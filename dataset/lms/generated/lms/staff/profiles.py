"""Staff profiles (LIB-STF-01 to LIB-STF-06, LIB-STF-48)."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, Forbidden, ValidationFailed
from lms.events.queries import open_event_ids_of_staff
from lms.staff import leave as leave_service
from lms.staff import shifts
from lms.staff.common import audit, get_or_404, require_branch_active, require_ref
from lms.staff.common import own_profile as own_profile
from lms.staff.common import profile_of_user as profile_of_user
from lms.staff.models import Shift, StaffProfile
from lms.staff.rules import FULL_TIME_HOURS, LEAVE_DEFAULTS, weekly_hours_problems
from lms.staff.schemas import StaffOut, staff_out

_FIELDS = ("home_branch_id", "employment", "weekly_hours", "annual_leave_days", "is_active")


def get_profile_or_404(db: Session, staff_id: int) -> StaffProfile:
    return get_or_404(db, StaffProfile, staff_id, label="Staff profile", resource="staff")


def require_own_or_admin(db: Session, user: User, staff_id: int) -> None:
    """Reading another staff member's data is ``403 FORBIDDEN`` (27.2)."""
    if user.role == "admin":
        return
    profile = profile_of_user(db, user.id)
    if profile is None or profile.id != staff_id:
        raise Forbidden("Only your own staff data can be accessed")


def to_out(db: Session, profile: StaffProfile) -> StaffOut:
    user = db.get(User, profile.user_id)
    assert user is not None
    return staff_out(profile, user.full_name, user.email)


def _snapshot(profile: StaffProfile) -> dict[str, Any]:
    return {name: getattr(profile, name) for name in _FIELDS}


def _apply_defaults(
    employment: str, weekly_hours: int | None, annual_leave_days: int | None
) -> tuple[int | None, int]:
    if weekly_hours is None and employment == "full_time":
        weekly_hours = FULL_TIME_HOURS
    if annual_leave_days is None:
        annual_leave_days = LEAVE_DEFAULTS[employment]
    return weekly_hours, annual_leave_days


def _validate_input(
    employment: str,
    weekly_hours: int | None,
    annual_leave_days: int | None,
    started_on: datetime.date,
    today: datetime.date,
) -> None:
    problems = weekly_hours_problems(employment, weekly_hours, annual_leave_days)
    if started_on > today:
        problems.append({"field": "started_on", "problem": "started_on must not be after today"})
    if problems:
        raise ValidationFailed(problems)


def _require_assignable(db: Session, user_id: int, home_branch_id: int) -> None:
    """The user and the branch exist and the user may get a profile at an active branch."""
    user = require_ref(db, User, "user_id", user_id)
    branch = require_ref(db, Branch, "home_branch_id", home_branch_id)
    if not user.is_active:
        raise Conflict("The user is inactive", code="USER_INACTIVE")
    if user.role == "member":
        raise Conflict("Members cannot have a staff profile", code="NOT_STAFF_ROLE")
    if profile_of_user(db, user_id) is not None:
        raise Conflict("The user already has a staff profile", details={"field": "user_id"})
    require_branch_active(branch, "home_branch_id")


def create_profile(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    user_id: int,
    home_branch_id: int,
    employment: str,
    weekly_hours: int | None,
    annual_leave_days: int | None,
    started_on: datetime.date,
) -> StaffProfile:
    """LIB-STF-01, LIB-STF-02."""
    weekly_hours, annual_leave_days = _apply_defaults(employment, weekly_hours, annual_leave_days)
    _validate_input(employment, weekly_hours, annual_leave_days, started_on, now.date())
    assert weekly_hours is not None
    _require_assignable(db, user_id, home_branch_id)
    profile = StaffProfile(
        user_id=user_id,
        home_branch_id=home_branch_id,
        employment=employment,
        weekly_hours=weekly_hours,
        annual_leave_days=annual_leave_days,
        started_on=started_on,
        is_active=True,
    )
    db.add(profile)
    db.flush()
    details = {**_snapshot(profile), "user_id": user_id, "started_on": started_on.isoformat()}
    audit(db, now, actor.id, "staff_created", "staff", profile.id, details)
    return profile


def require_no_open_events(db: Session, now: datetime.datetime, profile: StaffProfile) -> None:
    """LIB-EVT-43: a staff profile responsible for a ``draft`` or upcoming ``published`` event cannot be
    deactivated."""
    event_ids = open_event_ids_of_staff(db, profile.id, now)
    if event_ids:
        raise Conflict(
            "The staff member is responsible for events", code="STAFF_HAS_EVENTS", details={"event_ids": event_ids}
        )


def deactivate(db: Session, now: datetime.datetime, actor_id: int | None, profile: StaffProfile) -> None:
    """LIB-STF-04: cancel the planned shifts that start after now and the pending leave requests."""
    for shift in shifts.planned_shifts(db, Shift.staff_id == profile.id, Shift.date >= now.date()):
        if shift.start_at > now:
            shifts.cancel_shift(db, now, actor_id, shift, "staff_deactivated")
    for leave in leave_service.pending_requests(db, profile.id):
        leave_service.mark_cancelled(db, now, actor_id, leave)


def _check_new_branch(db: Session, fields: dict[str, Any], profile: StaffProfile) -> None:
    """A changed home branch must exist and be active."""
    if "home_branch_id" in fields and fields["home_branch_id"] != profile.home_branch_id:
        branch = require_ref(db, Branch, "home_branch_id", fields["home_branch_id"])
        require_branch_active(branch, "home_branch_id")


def _log_update(
    db: Session, now: datetime.datetime, actor_id: int, profile: StaffProfile, details: dict[str, Any]
) -> None:
    audit(db, now, actor_id, "staff_updated", "staff", profile.id, details)


def update_profile(
    db: Session, now: datetime.datetime, actor: User, profile: StaffProfile, fields: dict[str, Any]
) -> StaffProfile:
    """LIB-STF-03, LIB-STF-04."""
    new = {name: fields.get(name, getattr(profile, name)) for name in _FIELDS}
    problems = weekly_hours_problems(new["employment"], new["weekly_hours"], new["annual_leave_days"])
    if problems:
        raise ValidationFailed(problems)
    _check_new_branch(db, fields, profile)
    old = _snapshot(profile)
    deactivating = profile.is_active and new["is_active"] is False
    if deactivating:
        require_no_open_events(db, now, profile)
    for name, value in new.items():
        setattr(profile, name, value)
    diff = changes(old, _snapshot(profile))
    if diff:
        _log_update(db, now, actor.id, profile, diff)
    if deactivating:
        deactivate(db, now, actor.id, profile)
    return profile


def on_user_deactivated(db: Session, now: datetime.datetime, actor: User, user: User) -> None:
    """LIB-STF-06, LIB-STF-48: called before a user is deactivated."""
    profile = profile_of_user(db, user.id)
    if profile is None:
        return
    if shifts.in_progress_shift_exists(db, profile.id):
        raise Conflict("The user has a shift in progress", code="SHIFT_IN_PROGRESS", details={"staff_id": profile.id})
    if profile.is_active:
        require_no_open_events(db, now, profile)
        profile.is_active = False
        _log_update(db, now, actor.id, profile, {"is_active": {"old": True, "new": False}})
        deactivate(db, now, actor.id, profile)


def list_stmt(
    *, home_branch_id: int | None = None, employment: str | None = None, is_active: bool | None = None
) -> sa.Select[tuple[StaffProfile]]:
    """LIB-STF-05."""
    conditions: list[sa.ColumnElement[bool]] = []
    if home_branch_id is not None:
        conditions.append(StaffProfile.home_branch_id == home_branch_id)
    if employment is not None:
        conditions.append(StaffProfile.employment == employment)
    if is_active is not None:
        conditions.append(StaffProfile.is_active == is_active)
    return sa.select(StaffProfile).where(*conditions).order_by(StaffProfile.id)
