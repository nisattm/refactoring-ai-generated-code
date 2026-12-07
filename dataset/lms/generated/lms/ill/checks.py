"""Checks shared by the interlibrary files: status conflicts, missing objects and missing branches."""

from __future__ import annotations

from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound, reference_not_found

T = TypeVar("T")


def invalid_status(entity: Any) -> Conflict:
    """The conflict for an operation that the status of ``entity`` does not allow."""
    return Conflict(
        f"The request has status {entity.status}", code="INVALID_ILL_STATUS", details={"status": entity.status}
    )


def get_or_404(db: Session, model: type[T], entity_id: int, *, label: str, resource: str) -> T:
    """The ``model`` row with this id, or ``404 NOT_FOUND``."""
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return entity


def require_branch_exists(db: Session, field: str, branch_id: int) -> Branch:
    """The branch of a request body field, or the reference-not-found error for ``field``."""
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found(field, branch_id)
    return branch
