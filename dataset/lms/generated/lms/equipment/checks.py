"""Business-rule checks shared by lending and reservations (LIB-EQ-13, LIB-EQ-28)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.equipment.models import EquipmentLoan, EquipmentReservation
from lms.equipment.rules import DEBT_BLOCK
from lms.fines import service as fines
from lms.loans.models import Loan


def error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def ensure_branch_active(branch: Branch) -> None:
    if not branch.is_active:
        raise error("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", field="branch_id", id=branch.id)


def total_debt(db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    return fines.outstanding_fees(db, member_id) + fines.accrued_late_fees(db, member_id, now, holidays)


def ensure_debt_below_block(
    db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date], message: str
) -> None:
    debt = total_debt(db, member_id, now, holidays)
    if debt >= DEBT_BLOCK:
        raise error("MEMBER_BLOCKED_BY_DEBT", message, total_debt=format_amount(debt))


def has_overdue_book_loan(db: Session, member_id: int, today: datetime.date) -> bool:
    stmt = sa.select(Loan.id).where(Loan.member_id == member_id, Loan.status == "open", Loan.due_date < today)
    return db.scalar(stmt.limit(1)) is not None


def open_loans_of(db: Session, member_id: int, type_id: int | None = None) -> int:
    stmt = sa.select(sa.func.count()).select_from(EquipmentLoan).where(
        EquipmentLoan.member_id == member_id, EquipmentLoan.status == "open"
    )
    if type_id is not None:
        stmt = stmt.where(EquipmentLoan.type_id == type_id)
    return db.scalar(stmt) or 0


def booked_count(db: Session, member_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(EquipmentReservation).where(
        EquipmentReservation.member_id == member_id, EquipmentReservation.status == "booked"
    )
    return db.scalar(stmt) or 0
