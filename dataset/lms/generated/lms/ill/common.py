"""Errors shared by the services of module 18."""

from __future__ import annotations

from lms.core.errors import Conflict, NotFound


def ill_not_found(resource: str, label: str, entity_id: int) -> NotFound:
    """``404 NOT_FOUND`` for an addressed resource; ``label`` is the name used in the message."""
    return NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})


def invalid_ill_status(status: str) -> Conflict:
    """``409 INVALID_ILL_STATUS`` for an action that the current status does not allow."""
    return Conflict(f"The request has status {status}", code="INVALID_ILL_STATUS", details={"status": status})
