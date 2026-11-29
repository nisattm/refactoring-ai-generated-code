"""Pure loan rules shared by the service, the queries and the schemas (LIB-LOAN-02, LIB-LOAN-03, LIB-LOAN-08)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa

from lms.core.calendar import next_working_day
from lms.loans.models import Loan

OPEN = "open"
RETURNED = "returned"
LOST = "lost"


def due_date_after(start: datetime.date, loan_period_days: int, holidays: Container[datetime.date]) -> datetime.date:
    """LIB-LOAN-03, LIB-LOAN-08: the next working day on or after ``start`` + the loan period."""
    return next_working_day(start + datetime.timedelta(days=loan_period_days), holidays)


def is_overdue(loan: Loan, today: datetime.date) -> bool:
    """LIB-LOAN-02."""
    return loan.status == OPEN and today > loan.due_date


def overdue_clause(today: datetime.date) -> sa.ColumnElement[bool]:
    """SQL form of :func:`is_overdue`."""
    return sa.and_(Loan.status == OPEN, Loan.due_date < today)
