"""Monetary rules of module 7: late-fee calculation and fee constants (LIB-FEE-02 to LIB-FEE-04)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

from lms.core.calendar import working_days_between
from lms.core.money import ZERO, quantize
from lms.loans.models import Loan

LATE_FEE_CAP = Decimal("100.00")
LOST_PROCESSING_FEE = Decimal("25.00")
BLOCKING_DEBT = Decimal("50.00")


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


def is_blocking_debt(total_debt: Decimal) -> bool:
    """A total debt at or above the threshold blocks the member."""
    return total_debt >= BLOCKING_DEBT
