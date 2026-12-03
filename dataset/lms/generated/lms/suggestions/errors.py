"""Errors shared by the modules of the suggestions package."""

from __future__ import annotations

from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound
from lms.suggestions.models import Suggestion


def suggestion_not_found(suggestion_id: int) -> NotFound:
    return NotFound(
        f"Suggestion {suggestion_id} does not exist", details={"resource": "suggestion", "id": suggestion_id}
    )


def invalid_status(suggestion: Suggestion, action: str) -> Conflict:
    """LIB-SUG-46 and the other ``INVALID_SUGGESTION_STATUS`` cases."""
    return Conflict(
        f"Suggestion {suggestion.id} has status {suggestion.status}: {action} is not allowed",
        code="INVALID_SUGGESTION_STATUS",
        details={"id": suggestion.id, "status": suggestion.status},
    )


def branch_inactive(branch: Branch) -> Conflict:
    return Conflict(
        f"Branch {branch.code} is inactive",
        code="BRANCH_INACTIVE",
        details={"field": "branch_id", "id": branch.id},
    )
