"""Error builders shared by the course reserves services."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict, NotFound
from lms.courses.models import Course, ReadingListItem, ReserveLoan


def business_error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def course_closed(course: Course) -> Conflict:
    return business_error("INVALID_COURSE_STATUS", "The course is closed", status=course.status)


def item_removed(item: ReadingListItem) -> Conflict:
    return business_error("ITEM_REMOVED", "The reading list item was removed", id=item.id)


def loan_not_open(loan: ReserveLoan) -> Conflict:
    return business_error("RESERVE_LOAN_NOT_OPEN", "The reserve loan is not open", status=loan.status)


def resource_not_found(label: str, resource: str, resource_id: int) -> NotFound:
    return NotFound(f"{label} {resource_id} does not exist", details={"resource": resource, "id": resource_id})
