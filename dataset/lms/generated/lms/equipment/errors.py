"""Error helpers shared by the lending and reservation services of module 16."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict


def error(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` business-rule error with a module-specific code."""
    return Conflict(message, code=code, details=details)
