"""Business-rule errors shared by the staff modules."""

from __future__ import annotations

from typing import Any

from lms.branches.models import Branch
from lms.core.errors import Conflict


def rule_violation(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` with the module-specific ``code`` and the given ``details``."""
    return Conflict(message, code=code, details=details)


def branch_inactive(branch: Branch, field: str) -> Conflict:
    """``409 BRANCH_INACTIVE`` for the branch referenced by the request field ``field``."""
    return rule_violation("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", field=field, id=branch.id)
