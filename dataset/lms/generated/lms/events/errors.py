"""Error helpers shared by the services of module 20."""

from __future__ import annotations

from typing import Any

from lms.core.errors import Conflict, NotFound


def rule_violation(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` business-rule error with a module-specific code."""
    return Conflict(message, code=code, details=details)


def missing(resource: str, label: str, entity_id: int) -> NotFound:
    """A ``404`` for an addressed resource, e.g. ``missing("event_series", "Event series", 3)``."""
    return NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
