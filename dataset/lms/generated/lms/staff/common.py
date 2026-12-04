"""Helpers shared by the staff services: errors, audit records, lookups and small calculations."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.staff.models import StaffProfile


def conflict(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def branch_inactive(branch: Branch, *, field: str = "branch_id") -> Conflict:
    return conflict("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", field=field, id=branch.id)


def audit(
    db: Session,
    now: datetime.datetime,
    actor_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


# --- lookups --------------------------------------------------------------------------------------


def get_profile_or_404(db: Session, staff_id: int) -> StaffProfile:
    profile = db.get(StaffProfile, staff_id)
    if profile is None:
        raise NotFound(f"Staff profile {staff_id} does not exist", details={"resource": "staff", "id": staff_id})
    return profile


def profile_of_user(db: Session, user_id: int) -> StaffProfile | None:
    return db.scalar(sa.select(StaffProfile).where(StaffProfile.user_id == user_id))


def own_profile(db: Session, user: User) -> StaffProfile:
    """The staff profile of the authenticated user; ``409 NOT_STAFF`` without one (27.2)."""
    profile = profile_of_user(db, user.id)
    if profile is None:
        raise Conflict("The user has no staff profile", code="NOT_STAFF")
    return profile


def profile_by_reference(db: Session, field: str, staff_id: int) -> StaffProfile:
    """A staff profile named in a request body; ``404 NOT_FOUND`` with the field name if missing."""
    profile = db.get(StaffProfile, staff_id)
    if profile is None:
        raise reference_not_found(field, staff_id)
    return profile


def branch_by_reference(db: Session, field: str, branch_id: int) -> Branch:
    """A branch named in a request body; ``404 NOT_FOUND`` with the field name if missing."""
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found(field, branch_id)
    return branch


# --- calculations ---------------------------------------------------------------------------------


def minutes_of_day(t: datetime.time) -> int:
    return t.hour * 60 + t.minute


def hours_from_minutes(minutes: int) -> float:
    return round(minutes / 60, 1)


def year_bounds(year: int) -> tuple[datetime.date, datetime.date]:
    return datetime.date(year, 1, 1), datetime.date(year, 12, 31)
