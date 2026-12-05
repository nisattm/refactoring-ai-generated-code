"""Small query helpers shared by the modules of the equipment package."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.equipment.models import EquipmentLoan, EquipmentReservation


def count_where(db: Session, entity: Any, *conditions: Any) -> int:
    """The number of rows of ``entity`` that satisfy all ``conditions``."""
    stmt = sa.select(sa.func.count()).select_from(entity).where(*conditions)
    return db.scalar(stmt) or 0


def exists_where(db: Session, column: Any, *conditions: Any) -> bool:
    """Whether at least one row has ``column`` selected under all ``conditions``."""
    return db.scalar(sa.select(column).where(*conditions).limit(1)) is not None


def count_open_loans(db: Session, member_id: int, type_id: int | None = None) -> int:
    """The member's open equipment loans, optionally of one type."""
    conditions = [EquipmentLoan.member_id == member_id, EquipmentLoan.status == "open"]
    if type_id is not None:
        conditions.append(EquipmentLoan.type_id == type_id)
    return count_where(db, EquipmentLoan, *conditions)


def count_booked_reservations(db: Session, member_id: int) -> int:
    """The member's ``booked`` equipment reservations."""
    return count_where(
        db, EquipmentReservation, EquipmentReservation.member_id == member_id, EquipmentReservation.status == "booked"
    )
