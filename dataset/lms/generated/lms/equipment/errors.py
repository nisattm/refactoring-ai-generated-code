"""Business-rule error helper shared by the services of module 16."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict


def error(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` with a module-specific ``code``; ``details`` become the error details."""
    return Conflict(message, code=code, details=details)
