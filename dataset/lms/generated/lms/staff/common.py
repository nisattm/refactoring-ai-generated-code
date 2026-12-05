"""Helpers shared by the modules of the staff package."""

from __future__ import annotations

import datetime
from typing import Any

from lms.branches.models import Branch
from lms.core.errors import Conflict

DAY = datetime.timedelta(days=1)


def business_error(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` with a specific error code and detail fields."""
    return Conflict(message, code=code, details=details)


def branch_inactive_error(branch: Branch, field: str) -> Conflict:
    """``BRANCH_INACTIVE`` for the request field ``field`` that names an inactive branch."""
    return business_error("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", field=field, id=branch.id)


def minutes_of(t: datetime.time) -> int:
    """Minutes since midnight."""
    return t.hour * 60 + t.minute
