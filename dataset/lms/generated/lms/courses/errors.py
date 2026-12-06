"""Business-rule errors shared by the services of module 21."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict
from lms.courses.models import Course, ReadingListItem


def rule_error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def ensure_course_open(course: Course) -> None:
    """Raises ``INVALID_COURSE_STATUS`` for a closed course."""
    if course.status == "closed":
        raise rule_error("INVALID_COURSE_STATUS", "The course is closed", status=course.status)


def ensure_item_not_removed(item: ReadingListItem) -> None:
    if item.status == "removed":
        raise rule_error("ITEM_REMOVED", "The reading list item was removed", id=item.id)
