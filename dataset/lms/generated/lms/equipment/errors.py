"""Error helpers shared by the services of module 16."""

from __future__ import annotations

from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.core.errors import Conflict, NotFound

T = TypeVar("T")


def error(code: str, message: str, **details: Any) -> Conflict:
    """A ``409`` with a module-specific error code."""
    return Conflict(message, code=code, details=details)


def get_or_404(db: Session, model: type[T], entity_id: int, resource: str, label: str) -> T:
    """The row of ``model`` with the id, or ``404 NOT_FOUND`` naming ``resource`` (and ``label`` in the message)."""
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return entity
