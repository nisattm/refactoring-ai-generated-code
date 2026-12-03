"""Error helper shared by the services of module 20."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict


def rule_violation(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` business-rule failure with a module-specific error code."""
    return Conflict(message, code=code, details=details)
