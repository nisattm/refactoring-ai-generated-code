"""Lookups, branch checks and number formatting shared by announcements, threads and reports."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.db import Base
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.messaging.rules import ONE_DECIMAL


def get_or_404[M: Base](db: Session, model: type[M], entity_id: int, resource: str) -> M:
    """The row ``entity_id`` of ``model``; ``resource`` is its name in the error, such as ``thread``."""
    row = db.get(model, entity_id)
    if row is None:
        raise NotFound(
            f"{resource.replace('_', ' ').capitalize()} {entity_id} does not exist",
            details={"resource": resource, "id": entity_id},
        )
    return row


def require_branch_active(branch: Branch, field: str) -> None:
    """``409 BRANCH_INACTIVE`` if the branch is inactive; ``field`` names the request field that referenced it."""
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
        )


def check_active_branch(db: Session, field: str, branch_id: int | None) -> None:
    """For a branch given in a body: an unknown branch is ``422``, an inactive one ``409 BRANCH_INACTIVE``.

    ``None`` is accepted and checks nothing.
    """
    if branch_id is None:
        return
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise ValidationFailed.single(field, f"branch {branch_id} does not exist")
    require_branch_active(branch, field)


def one_decimal(value: Decimal) -> str:
    """``value`` rounded half up to one decimal place, as a plain string."""
    return format(value.quantize(ONE_DECIMAL, rounding=ROUND_HALF_UP), "f")
