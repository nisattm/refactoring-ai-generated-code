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
    """A calendar month as inclusive local dates and as local date-times ``[start, end)``."""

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

    def has_time(self, column: sa.ColumnElement[Any]) -> sa.ColumnElement[bool]:
        return sa.and_(column >= self.start, column < self.end)


def month_range(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    return datetime.date(year, month, 1), datetime.date(year, month, calendar.monthrange(year, month)[1])


def _count(db: Session, stmt: sa.Select[Any]) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0


def _sum(values: Iterable[Decimal]) -> Decimal:
    return sum(values, ZERO)


def _new_members(month: _Month, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Member.id).where(month.has_date(Member.membership_start))
    if branch_id is not None:
        stmt = stmt.where(Member.home_branch_id == branch_id)
    return stmt


def _loans_created(month: _Month, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Loan.id).where(month.has_date(Loan.loan_date))
    if branch_id is not None:
        stmt = stmt.where(Loan.branch_id == branch_id)
    return stmt


def _loans_returned(month: _Month, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Loan.id).where(Loan.status == "returned", month.has_date(Loan.returned_on))
    if branch_id is not None:
        stmt = stmt.where(Loan.return_branch_id == branch_id)
    return stmt


def _loans_lost(month: _Month, branch_id: int | None) -> sa.Select[Any]:
    stmt = (
        sa.select(Loan.id)
        .join(AuditEntry, sa.and_(AuditEntry.entity_type == "loan", AuditEntry.entity_id == Loan.id))
        .where(Loan.status == "lost", AuditEntry.event == "loan_lost", month.has_time(AuditEntry.at))
    )
    if branch_id is not None:
        stmt = stmt.where(Loan.branch_id == branch_id)
    return stmt


def _reservations(month: _Month, branch_id: int | None, *, status: str | None) -> sa.Select[Any]:
    """Reservations created in the month, or (with ``status``) closed in the month with that status."""
    if status is None:
        stmt = sa.select(Reservation.id).where(month.has_time(Reservation.created_at))
    else:
        stmt = sa.select(Reservation.id).where(Reservation.status == status, month.has_time(Reservation.closed_at))
    if branch_id is not None:
        stmt = stmt.where(Reservation.pickup_branch_id == branch_id)
    return stmt


# Amounts. With a branch, the branch of the related loan counts and fees without a loan are excluded.


def _fees_created(month: _Month, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Fee.amount).where(month.has_date(Fee.created_on))
    if branch_id is not None:
        stmt = stmt.join(Loan, Loan.id == Fee.loan_id).where(Loan.branch_id == branch_id)
    return stmt


def _fees_waived(month: _Month, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Fee.amount, Fee.paid_amount).where(Fee.status == "waived", month.has_time(Fee.waived_at))
    if branch_id is not None:
        stmt = stmt.join(Loan, Loan.id == Fee.loan_id).where(Loan.branch_id == branch_id)
    return stmt


def _payments_received(month: _Month, branch_id: int | None) -> sa.Select[Any]:
    if branch_id is None:
        return sa.select(Payment.amount).where(month.has_time(Payment.paid_at))
    return (
        sa.select(PaymentAllocation.amount)
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .join(Fee, Fee.id == PaymentAllocation.fee_id)
        .join(Loan, Loan.id == Fee.loan_id)
        .where(Loan.branch_id == branch_id, month.has_time(Payment.paid_at))
    )


def monthly_summary(db: Session, year: int, month: int, branch_id: int | None) -> MonthlySummaryOut:
    period = _Month.of(year, month)
    return MonthlySummaryOut(
        year=year,
        month=month,
        branch_id=branch_id,
        new_members=_count(db, _new_members(period, branch_id)),
        loans_created=_count(db, _loans_created(period, branch_id)),
        loans_returned=_count(db, _loans_returned(period, branch_id)),
        loans_lost=_count(db, _loans_lost(period, branch_id)),
        reservations_created=_count(db, _reservations(period, branch_id, status=None)),
        reservations_fulfilled=_count(db, _reservations(period, branch_id, status="fulfilled")),
        reservations_expired=_count(db, _reservations(period, branch_id, status="expired")),
        fees_created=format_amount(_sum(db.scalars(_fees_created(period, branch_id)))),
        payments_received=format_amount(_sum(db.scalars(_payments_received(period, branch_id)))),
        fees_waived=format_amount(_sum(amount - paid for amount, paid in db.execute(_fees_waived(period, branch_id)))),
    )
