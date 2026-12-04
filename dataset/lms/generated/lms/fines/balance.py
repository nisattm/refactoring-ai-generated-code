"""Fee amounts and member balances (LIB-FEE-02, LIB-LOAN-10)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.calendar import working_days_between
from lms.core.money import ZERO, quantize
from lms.courses.accrual import accrued_reserve_late_fees
from lms.equipment.accrual import accrued_equipment_late_fees
from lms.fines.models import Fee
from lms.ill.accrual import accrued_ill_late_fees
from lms.loans.models import Loan

LATE_FEE_CAP = Decimal("100.00")


def late_days_between(due_date: datetime.date, until: datetime.date, holidays: Container[datetime.date]) -> int:
    """LIB-LOAN-10: working days between the due date and ``until``."""
    return working_days_between(due_date, until, holidays)


def late_fee_amount(late_days: int, daily_fee: Decimal) -> Decimal:
    """LIB-FEE-02: ``min(late_days × daily_fee, 100.00)``, rounded once."""
    if late_days <= 0:
        return ZERO
    return quantize(min(late_days * daily_fee, LATE_FEE_CAP))


def accrued_late_fee(loan: Loan, today: datetime.date, holidays: Container[datetime.date]) -> Decimal:
    """LIB-FEE-02: the fee an open loan has accrued so far (``0.00`` while not overdue)."""
    return late_fee_amount(late_days_between(loan.due_date, today, holidays), loan.daily_fee)


def open_fees_stmt(member_id: int) -> sa.Select[tuple[Fee]]:
    """The member's open fees."""
    return sa.select(Fee).where(Fee.member_id == member_id, Fee.status == "open")


def outstanding_fees(db: Session, member_id: int) -> Decimal:
    """Sum of ``outstanding`` of the member's open fees."""
    return sum((fee.outstanding for fee in db.scalars(open_fees_stmt(member_id))), ZERO)


def accrued_late_fees(db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    """Sum of ``accrued_late_fee`` of the member's open overdue loans, including the open overdue
    equipment loans (LIB-EQ-14), the overdue incoming interlibrary requests (LIB-ILL-19) and the overdue
    reserve loans (LIB-CRS-36)."""
    today = now.date()
    overdue_loans = db.scalars(
        sa.select(Loan).where(Loan.member_id == member_id, Loan.status == "open", Loan.due_date < today)
    )
    books = sum((accrued_late_fee(loan, today, holidays) for loan in overdue_loans), ZERO)
    return (
        books
        + accrued_equipment_late_fees(db, member_id, now)
        + accrued_ill_late_fees(db, member_id, today)
        + accrued_reserve_late_fees(db, member_id, now)
    )
