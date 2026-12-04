"""Helpers shared by the service files of the package: lookups that fail with 404, the audit event
call and a refusal (code, message, details) that is raised or stored by the caller.

Not imported by ``usage.py``, which must stay free of imports from the other business modules."""

from __future__ import annotations

import datetime
from typing import Any, NamedTuple, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound

T = TypeVar("T")


def require(found: T | None, label: str, key: object, resource: str, key_name: str = "id") -> T:
    """``found`` itself, or a 404 that names the thing by ``label``, ``key`` and the ``details``."""
    if found is None:
        raise NotFound(f"{label} {key} does not exist", details={"resource": resource, key_name: key})
    return found


def get_or_404(db: Session, model: type[T], ident: int, label: str, resource: str) -> T:
    """The row of ``model`` with this primary key, or a 404."""
    return require(db.get(model, ident), label, ident, resource)


def record_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Write one audit event of the actor."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


class Problem(NamedTuple):
    """A refusal: error code, message and optional details. Raised as a conflict or stored by the gate."""

    code: str
    message: str
    details: dict[str, Any] | None = None

    def error(self) -> Conflict:
        if self.details is None:
            return Conflict(self.message, code=self.code)
        return Conflict(self.message, code=self.code, details=self.details)


def branch_inactive_problem(branch: Branch) -> Problem:
    return Problem("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", {"field": "branch_id", "id": branch.id})
