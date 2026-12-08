"""Business-rule errors shared by the services of module 21."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict, NotFound
from lms.courses.models import Course, ReadingListItem


def error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def not_found(label: str, resource: str, entity_id: int) -> NotFound:
    return NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})


def course_closed(course: Course) -> Conflict:
    return error("INVALID_COURSE_STATUS", "The course is closed", status=course.status)


def item_removed(item: ReadingListItem) -> Conflict:
    return error("ITEM_REMOVED", "The reading list item was removed", id=item.id)


def loan_not_open(status: str) -> Conflict:
    return error("RESERVE_LOAN_NOT_OPEN", "The reserve loan is not open", status=status)
