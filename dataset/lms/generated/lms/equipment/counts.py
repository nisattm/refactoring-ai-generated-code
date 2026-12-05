"""Per-member counts of open equipment loans and booked equipment reservations.

Depends on the models only, so that every other file of the module (and module 3) can use it.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.equipment.models import EquipmentLoan, EquipmentReservation


def open_loan_count(db: Session, member_id: int, type_id: int | None = None) -> int:
    """The member's open loans, optionally only those of one equipment type."""
    stmt = sa.select(sa.func.count()).select_from(EquipmentLoan).where(
        EquipmentLoan.member_id == member_id, EquipmentLoan.status == "open"
    )
    if type_id is not None:
        stmt = stmt.where(EquipmentLoan.type_id == type_id)
    return db.scalar(stmt) or 0


def booked_reservation_count(db: Session, member_id: int) -> int:
    """The member's reservations in status ``booked``."""
    stmt = sa.select(sa.func.count()).select_from(EquipmentReservation).where(
        EquipmentReservation.member_id == member_id, EquipmentReservation.status == "booked"
    )
    return db.scalar(stmt) or 0
