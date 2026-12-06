"""Errors raised by several staff modules."""

from __future__ import annotations

from typing import Any

from lms.branches.models import Branch
from lms.core.errors import Conflict


def business_error(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` with a specific error code and details."""
    return Conflict(message, code=code, details=details)


def branch_inactive(branch: Branch, field: str) -> Conflict:
    """``BRANCH_INACTIVE`` for the branch given in the request field ``field``."""
    return business_error("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", field=field, id=branch.id)
