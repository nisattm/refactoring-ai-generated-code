"""Helpers shared by the service files of the access package: lookups that fail with ``NotFound``, the audit
event call, and error descriptions that more than one check needs."""

from __future__ import annotations

import datetime
from typing import Any, NamedTuple, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound

T = TypeVar("T")


def not_found(label: str, resource: str, key: str, value: object) -> NotFound:
    """The error for a missing row, found by ``key`` (``id``, ``code`` or ``card_no``)."""
    return NotFound(f"{label} {value} does not exist", details={"resource": resource, key: value})


def get_or_404(db: Session, model: type[T], row_id: int, *, label: str, resource: str) -> T:
    """The row with this primary key, or ``NotFound``."""
    row = db.get(model, row_id)
    if row is None:
        raise not_found(label, resource, "id", row_id)
    return row


def record_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Write one audit event of ``actor`` at ``now``."""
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
    """A refusal: an error code, its message and optional details. Raised as ``Conflict`` by a service, or
    stored as a denied scan by the gate."""

    code: str
    message: str
    details: dict[str, Any] | None = None

    def conflict(self) -> Conflict:
        if self.details is None:
            return Conflict(self.message, code=self.code)
        return Conflict(self.message, code=self.code, details=self.details)


def branch_inactive(branch: Branch) -> Problem:
    return Problem(
        "BRANCH_INACTIVE", f"Branch {branch.code} is inactive", {"field": "branch_id", "id": branch.id}
    )
