"""Error helpers shared by the services of module 20."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict


def business_error(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` with a specific error code and its ``details``."""
    return Conflict(message, code=code, details=details)
