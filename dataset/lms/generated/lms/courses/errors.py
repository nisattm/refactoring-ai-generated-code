"""Business-rule errors of module 21 that are raised in more than one place."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict


def rule_violation(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` with the module-specific error ``code``."""
    return Conflict(message, code=code, details=details)


def course_closed(status: str) -> Conflict:
    return rule_violation("INVALID_COURSE_STATUS", "The course is closed", status=status)


def item_removed(item_id: int) -> Conflict:
    return rule_violation("ITEM_REMOVED", "The reading list item was removed", id=item_id)


def reserve_loan_not_open(status: str) -> Conflict:
    return rule_violation("RESERVE_LOAN_NOT_OPEN", "The reserve loan is not open", status=status)
