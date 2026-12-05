"""Error constructors shared by the staff modules."""

from __future__ import annotations

from typing import Any

from lms.branches.models import Branch
from lms.core.errors import Conflict


def rule_violation(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` business-rule error with a module-specific ``code``."""
    return Conflict(message, code=code, details=details)


def branch_inactive(branch: Branch, field: str) -> Conflict:
    return rule_violation("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", field=field, id=branch.id)
