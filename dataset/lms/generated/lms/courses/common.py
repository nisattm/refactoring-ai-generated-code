"""Helpers shared by the files of module 21: errors, lookups, audit entries and common guards.

Imports only the core errors, the audit log and the models of this module, so it creates no import cycle.
"""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.courses.models import COURSE_CLOSED, ITEM_REMOVED, LOAN_OPEN, Course, ReadingListItem, ReserveLoan

T = TypeVar("T")


def error(code: str, message: str, **details: Any) -> Conflict:
    """A business-rule conflict with the given module error code."""
    return Conflict(message, code=code, details=details)


def get_or_404(db: Session, model: type[T], id: int, label: str, resource: str) -> T:
    """The row of ``model`` with the id, or ``NotFound`` saying ``"<label> <id> does not exist"``."""
    obj = db.get(model, id)
    if obj is None:
        raise NotFound(f"{label} {id} does not exist", details={"resource": resource, "id": id})
    return obj


def audit(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Write one audit log entry at ``now``."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def require_course_not_closed(course: Course) -> None:
    if course.status == COURSE_CLOSED:
        raise error("INVALID_COURSE_STATUS", "The course is closed", status=course.status)


def require_item_not_removed(item: ReadingListItem) -> None:
    if item.status == ITEM_REMOVED:
        raise error("ITEM_REMOVED", "The reading list item was removed", id=item.id)


def require_loan_open(loan: ReserveLoan) -> None:
    if loan.status != LOAN_OPEN:
        raise error("RESERVE_LOAN_NOT_OPEN", "The reserve loan is not open", status=loan.status)


def require_course_running(course: Course, today: datetime.date) -> None:
    if not course.is_running_on(today):
        raise error("COURSE_NOT_RUNNING", "The course is not running today", status=course.status)
