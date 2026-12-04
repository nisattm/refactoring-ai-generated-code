"""Helpers shared by the announcement, thread and report code."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, TypeVar

from sqlalchemy.orm import Session

from lms.core.errors import Conflict, NotFound
from lms.messaging.rules import RATE_QUANTUM

if TYPE_CHECKING:
    from lms.branches.models import Branch

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], object_id: int, resource: str) -> T:
    """The row with the id, or ``404 NOT_FOUND`` naming the resource (for example ``"thread"``)."""
    row = db.get(model, object_id)
    if row is None:
        raise NotFound(
            f"{resource.capitalize()} {object_id} does not exist", details={"resource": resource, "id": object_id}
        )
    return row


def ensure_branch_active(branch: Branch, field: str) -> None:
    """An inactive branch is ``409 BRANCH_INACTIVE``."""
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
        )


def format_one_decimal(value: Decimal) -> str:
    """The value with one decimal place, rounded half up, as a string."""
    return format(value.quantize(RATE_QUANTUM, rounding=ROUND_HALF_UP), "f")
