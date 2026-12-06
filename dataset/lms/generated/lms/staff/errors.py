"""Error builders shared by the staff modules."""

from __future__ import annotations

from typing import Any

from lms.branches.models import Branch
from lms.core.errors import Conflict


def rule_error(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` business-rule error with a specific ``code``."""
    return Conflict(message, code=code, details=details)


def branch_inactive(branch: Branch, field: str = "branch_id") -> Conflict:
    return rule_error("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", field=field, id=branch.id)
