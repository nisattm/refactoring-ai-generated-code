"""Monthly summary report (LIB-REP-03).

Every figure is built as a statement over one table; ``branch_id`` narrows each statement
by the branch column that is relevant for that figure.
"""

from __future__ import annotations

import calendar
import datetime
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.models import AuditEntry
from lms.core.clock import LOCAL_TZ
from lms.core.money import ZERO, format_amount
from lms.fines.models import Fee, Payment, PaymentAllocation
from lms.loans.models import Loan
from lms.members.models import Member
from lms.reports.schemas import MonthlySummaryOut
from lms.reservations.models import Reservation


def month_range(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    """First and last date of the month."""
    return datetime.date(year, month, 1), datetime.date(year, month, calendar.monthrange(year, month)[1])


class _Period:
    """Predicates for the dates of one month: plain dates and local date-times."""

    def __init__(self, first: datetime.date, last: datetime.date) -> None:
        self.first = first
        self.last = last
        self.start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
        self.end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)

    def date_in(self, column: sa.ColumnElement[Any]) -> sa.ColumnElement[bool]:
        return sa.and_(column >= self.first, column <= self.last)

    def at_in(self, column: sa.ColumnElement[Any]) -> sa.ColumnElement[bool]:
        return sa.and_(column >= self.start, column < self.end)


def _count(db: Session, stmt: sa.Select[Any]) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0


def _sum(values: Iterable[Decimal]) -> Decimal:
    return sum(values, ZERO)


def _member_counts(db: Session, period: _Period, branch_id: int | None) -> dict[str, int]:
    members = sa.select(Member.id).where(period.date_in(Member.membership_start))
    if branch_id is not None:
        members = members.where(Member.home_branch_id == branch_id)
    return {"new_members": _count(db, members)}


def _loan_counts(db: Session, period: _Period, branch_id: int | None) -> dict[str, int]:
    created = sa.select(Loan.id).where(period.date_in(Loan.loan_date))
    returned = sa.select(Loan.id).where(Loan.status == "returned", period.date_in(Loan.returned_on))
    lost = (
        sa.select(Loan.id)
        .join(AuditEntry, sa.and_(AuditEntry.entity_type == "loan", AuditEntry.entity_id == Loan.id))
        .where(Loan.status == "lost", AuditEntry.event == "loan_lost", period.at_in(AuditEntry.at))
    )
    if branch_id is not None:
        created = created.where(Loan.branch_id == branch_id)
        returned = returned.where(Loan.return_branch_id == branch_id)
        lost = lost.where(Loan.branch_id == branch_id)
    return {
        "loans_created": _count(db, created),
        "loans_returned": _count(db, returned),
        "loans_lost": _count(db, lost),
    }


def _reservation_counts(db: Session, period: _Period, branch_id: int | None) -> dict[str, int]:
    created = sa.select(Reservation.id).where(period.at_in(Reservation.created_at))
    fulfilled = sa.select(Reservation.id).where(
        Reservation.status == "fulfilled", period.at_in(Reservation.closed_at)
    )
    expired = sa.select(Reservation.id).where(Reservation.status == "expired", period.at_in(Reservation.closed_at))
    if branch_id is not None:
        created = created.where(Reservation.pickup_branch_id == branch_id)
        fulfilled = fulfilled.where(Reservation.pickup_branch_id == branch_id)
        expired = expired.where(Reservation.pickup_branch_id == branch_id)
    return {
        "reservations_created": _count(db, created),
        "reservations_fulfilled": _count(db, fulfilled),
        "reservations_expired": _count(db, expired),
    }


def _amounts(db: Session, period: _Period, branch_id: int | None) -> dict[str, str]:
    """Fee and payment totals.

    With a branch, the branch of the related loan counts and fees without a loan are excluded.
    """
    fees = sa.select(Fee.amount).where(period.date_in(Fee.created_on))
    waived = sa.select(Fee.amount, Fee.paid_amount).where(Fee.status == "waived", period.at_in(Fee.waived_at))
    if branch_id is None:
        payments = sa.select(Payment.amount).where(period.at_in(Payment.paid_at))
    else:
        fees = fees.join(Loan, Loan.id == Fee.loan_id).where(Loan.branch_id == branch_id)
        waived = waived.join(Loan, Loan.id == Fee.loan_id).where(Loan.branch_id == branch_id)
        payments = (
            sa.select(PaymentAllocation.amount)
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .join(Fee, Fee.id == PaymentAllocation.fee_id)
            .join(Loan, Loan.id == Fee.loan_id)
            .where(Loan.branch_id == branch_id, period.at_in(Payment.paid_at))
        )
    return {
        "fees_created": format_amount(_sum(db.scalars(fees))),
        "payments_received": format_amount(_sum(db.scalars(payments))),
        "fees_waived": format_amount(_sum(amount - paid for amount, paid in db.execute(waived))),
    }


def monthly_summary(db: Session, year: int, month: int, branch_id: int | None) -> MonthlySummaryOut:
    period = _Period(*month_range(year, month))
    return MonthlySummaryOut(
        year=year,
        month=month,
        branch_id=branch_id,
        **_member_counts(db, period, branch_id),
        **_loan_counts(db, period, branch_id),
        **_reservation_counts(db, period, branch_id),
        **_amounts(db, period, branch_id),
    )
