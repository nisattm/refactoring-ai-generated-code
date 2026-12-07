"""Small helpers shared by the files of module 27."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from lms.branches.models import Branch
from lms.core.errors import Conflict


def branch_inactive_error(branch: Branch) -> Conflict:
    """``409 BRANCH_INACTIVE`` for a ``branch_id`` that names an inactive branch."""
    return Conflict(
        f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": "branch_id", "id": branch.id}
    )


def format_tenths(value: Decimal) -> str:
    """``value`` rounded half up to one decimal place, as a string."""
    return format(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP), "f")
