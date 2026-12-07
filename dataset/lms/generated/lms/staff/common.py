"""Service helpers shared by the files of module 19."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.staff.models import StaffProfile

M = TypeVar("M")


def error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def get_or_404(db: Session, model: type[M], entity_id: int, *, label: str, resource: str) -> M:
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return entity


def require_ref(db: Session, model: type[M], field: str, value: int) -> M:
    """The entity named by a request field; ``404 NOT_FOUND`` with the field when it does not exist."""
    entity = db.get(model, value)
    if entity is None:
        raise reference_not_found(field, value)
    return entity


def require_branch_active(branch: Branch, field: str) -> None:
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive",
            code="BRANCH_INACTIVE",
            details={"field": field, "id": branch.id},
        )


def profile_of_user(db: Session, user_id: int) -> StaffProfile | None:
    return db.scalar(sa.select(StaffProfile).where(StaffProfile.user_id == user_id))


def own_profile(db: Session, user: User) -> StaffProfile:
    """The staff profile of the authenticated user; ``409 NOT_STAFF`` without one (27.2)."""
    profile = profile_of_user(db, user.id)
    if profile is None:
        raise Conflict("The user has no staff profile", code="NOT_STAFF")
    return profile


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
