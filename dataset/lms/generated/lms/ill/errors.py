"""Errors shared by the services of module 18."""

from __future__ import annotations

from lms.core.errors import Conflict


def invalid_status(status: str) -> Conflict:
    """The addressed request (incoming or outgoing) is in a status that does not allow the action."""
    return Conflict(f"The request has status {status}", code="INVALID_ILL_STATUS", details={"status": status})
