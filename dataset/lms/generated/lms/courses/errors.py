"""Business-rule errors shared by the course reserves modules."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict
from lms.courses.models import Course, ReadingListItem, ReserveLoan


def business_error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def require_course_not_closed(course: Course) -> None:
    if course.status == "closed":
        raise business_error("INVALID_COURSE_STATUS", "The course is closed", status=course.status)


def require_item_not_removed(item: ReadingListItem) -> None:
    if item.status == "removed":
        raise business_error("ITEM_REMOVED", "The reading list item was removed", id=item.id)


def require_loan_open(loan: ReserveLoan) -> None:
    if loan.status != "open":
        raise business_error("RESERVE_LOAN_NOT_OPEN", "The reserve loan is not open", status=loan.status)
