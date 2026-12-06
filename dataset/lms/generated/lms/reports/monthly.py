"""Monthly summary (LIB-REP-03)."""

from __future__ import annotations

import calendar
import datetime
from collections.abc import Iterable
from dataclasses import dataclass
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


@dataclass(frozen=True)
class _Month:
    """The inclusive local dates of one month and the local date-times ``[start, end)`` covering them."""

    first: datetime.date
    last: datetime.date
    start: datetime.datetime
    end: datetime.datetime

    @classmethod
    def of(cls, year: int, month: int) -> _Month:
        first, last = month_range(year, month)
        start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
        end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
        return cls(first, last, start, end)

    def has_date(self, column: sa.ColumnElement[Any]) -> sa.ColumnElement[bool]:
        return sa.and_(column >= self.first, column <= self.last)

    def has_moment(self, column: sa.ColumnElement[Any]) -> sa.ColumnElement[bool]:
        return sa.and_(column >= self.start, column < self.end)


def month_range(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    return datetime.date(year, month, 1), datetime.date(year, month, calendar.monthrange(year, month)[1])


def _count(db: Session, stmt: sa.Select[Any]) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0


def _sum(values: Iterable[Decimal]) -> Decimal:
    return sum(values, ZERO)


def _member_query(month: _Month, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Member.id).where(month.has_date(Member.membership_start))
    if branch_id is not None:
        stmt = stmt.where(Member.home_branch_id == branch_id)
    return stmt


def _loan_queries(month: _Month, branch_id: int | None) -> tuple[sa.Select[Any], sa.Select[Any], sa.Select[Any]]:
    """Loans created, returned and lost in the month."""
    created = sa.select(Loan.id).where(month.has_date(Loan.loan_date))
    returned = sa.select(Loan.id).where(Loan.status == "returned", month.has_date(Loan.returned_on))
    lost = (
        sa.select(Loan.id)
        .join(AuditEntry, sa.and_(AuditEntry.entity_type == "loan", AuditEntry.entity_id == Loan.id))
        .where(Loan.status == "lost", AuditEntry.event == "loan_lost", month.has_moment(AuditEntry.at))
    )
    if branch_id is not None:
        created = created.where(Loan.branch_id == branch_id)
        returned = returned.where(Loan.return_branch_id == branch_id)
        lost = lost.where(Loan.branch_id == branch_id)
    return created, returned, lost


def _reservation_queries(
    month: _Month, branch_id: int | None
) -> tuple[sa.Select[Any], sa.Select[Any], sa.Select[Any]]:
    """Reservations created, fulfilled and expired in the month."""
    created = sa.select(Reservation.id).where(month.has_moment(Reservation.created_at))
    fulfilled = sa.select(Reservation.id).where(
        Reservation.status == "fulfilled", month.has_moment(Reservation.closed_at)
    )
    expired = sa.select(Reservation.id).where(Reservation.status == "expired", month.has_moment(Reservation.closed_at))
    if branch_id is not None:
        created = created.where(Reservation.pickup_branch_id == branch_id)
        fulfilled = fulfilled.where(Reservation.pickup_branch_id == branch_id)
        expired = expired.where(Reservation.pickup_branch_id == branch_id)
    return created, fulfilled, expired


def _amount_queries(month: _Month, branch_id: int | None) -> tuple[sa.Select[Any], sa.Select[Any], sa.Select[Any]]:
    """Fees created, payments received and fees waived in the month.

    With a branch, the branch of the related loan counts and fees without a loan are excluded.
    """
    fees = sa.select(Fee.amount).where(month.has_date(Fee.created_on))
    waived = sa.select(Fee.amount, Fee.paid_amount).where(Fee.status == "waived", month.has_moment(Fee.waived_at))
    if branch_id is None:
        payments = sa.select(Payment.amount).where(month.has_moment(Payment.paid_at))
    else:
        fees = fees.join(Loan, Loan.id == Fee.loan_id).where(Loan.branch_id == branch_id)
        waived = waived.join(Loan, Loan.id == Fee.loan_id).where(Loan.branch_id == branch_id)
        payments = (
            sa.select(PaymentAllocation.amount)
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .join(Fee, Fee.id == PaymentAllocation.fee_id)
            .join(Loan, Loan.id == Fee.loan_id)
            .where(Loan.branch_id == branch_id, month.has_moment(Payment.paid_at))
        )
    return fees, payments, waived


def monthly_summary(db: Session, year: int, month: int, branch_id: int | None) -> MonthlySummaryOut:
    period = _Month.of(year, month)
    loans_created, loans_returned, loans_lost = _loan_queries(period, branch_id)
    res_created, res_fulfilled, res_expired = _reservation_queries(period, branch_id)
    fees, payments, waived = _amount_queries(period, branch_id)

    return MonthlySummaryOut(
        year=year,
        month=month,
        branch_id=branch_id,
        new_members=_count(db, _member_query(period, branch_id)),
        loans_created=_count(db, loans_created),
        loans_returned=_count(db, loans_returned),
        loans_lost=_count(db, loans_lost),
        reservations_created=_count(db, res_created),
        reservations_fulfilled=_count(db, res_fulfilled),
        reservations_expired=_count(db, res_expired),
        fees_created=format_amount(_sum(db.scalars(fees))),
        payments_received=format_amount(_sum(db.scalars(payments))),
        fees_waived=format_amount(_sum(amount - paid for amount, paid in db.execute(waived))),
    )
