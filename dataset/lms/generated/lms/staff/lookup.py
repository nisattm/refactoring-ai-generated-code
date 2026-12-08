"""Lookup of the staff profile of a user or an id."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.errors import Conflict, NotFound
from lms.staff.models import StaffProfile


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
