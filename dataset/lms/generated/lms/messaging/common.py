"""Helpers shared by announcements, threads and reports: lookups, the branch check and the rate format.

Not imported by `usage.py`."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import TypeVar

from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.messaging.rules import ONE_DECIMAL

_T = TypeVar("_T")


def get_or_404(db: Session, model: type[_T], object_id: int, resource: str) -> _T:
    """The row of ``model`` with the id, or ``404`` that names the ``resource`` (for example ``thread``)."""
    row = db.get(model, object_id)
    if row is None:
        raise NotFound(
            f"{resource.capitalize()} {object_id} does not exist",
            details={"resource": resource, "id": object_id},
        )
    return row


def ensure_branch_active(branch: Branch, field: str) -> None:
    """``409 BRANCH_INACTIVE`` when the branch is inactive."""
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
        )


def check_active_branch(db: Session, field: str, branch_id: int) -> None:
    """An unknown branch is ``422`` on ``field``, an inactive one ``409 BRANCH_INACTIVE``."""
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise ValidationFailed.single(field, f"branch {branch_id} does not exist")
    ensure_branch_active(branch, field)


def one_decimal(value: Decimal) -> str:
    """``value`` rounded half up to one decimal place, as a plain string."""
    return format(value.quantize(ONE_DECIMAL, rounding=ROUND_HALF_UP), "f")
