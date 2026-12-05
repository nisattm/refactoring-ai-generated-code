"""The ``409`` error shared by the services of module 21."""

from __future__ import annotations

from lms.core.errors import Conflict


def business_error(code: str, message: str, **details: object) -> Conflict:
    """A ``409`` with a module specific error ``code``; the keyword arguments become the ``details``."""
    return Conflict(message, code=code, details=details)
