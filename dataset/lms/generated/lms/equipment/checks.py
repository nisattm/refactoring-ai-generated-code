"""Checks shared by lending and reservations (LIB-EQ-13, LIB-EQ-26).

Each check takes the message of its caller, so that the wording of the two flows can differ.
"""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.equipment.inventory import has_valid_training
from lms.equipment.models import EquipmentType
from lms.equipment.rules import DEBT_BLOCK, EQUIPMENT_RULES
from lms.fines import service as fines
from lms.members.models import Member


def error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def total_debt(db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    return fines.outstanding_fees(db, member_id) + fines.accrued_late_fees(db, member_id, now, holidays)


def require_branch_active(branch: Branch, message: str) -> None:
    """``BRANCH_INACTIVE`` when the branch is not active."""
    if not branch.is_active:
        raise error("BRANCH_INACTIVE", message, field="branch_id", id=branch.id)


def require_no_debt_block(
    db: Session, member: Member, now: datetime.datetime, holidays: Container[datetime.date], message: str
) -> None:
    """``MEMBER_BLOCKED_BY_DEBT`` when the member's debt is at or above ``DEBT_BLOCK``."""
    debt = total_debt(db, member.id, now, holidays)
    if debt >= DEBT_BLOCK:
        raise error("MEMBER_BLOCKED_BY_DEBT", message, total_debt=format_amount(debt))


def require_training(
    db: Session, member: Member, equipment_type: EquipmentType, day: datetime.date, message: str
) -> None:
    """``TRAINING_REQUIRED`` when the type and the membership type need a training that the member lacks on ``day``."""
    if (
        equipment_type.requires_training
        and EQUIPMENT_RULES[member.membership_type].training_needed
        and not has_valid_training(db, member.id, equipment_type.id, day)
    ):
        raise error("TRAINING_REQUIRED", message)
