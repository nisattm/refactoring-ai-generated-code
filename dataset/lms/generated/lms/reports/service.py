"""Business logic of module 10: reports (LIB-REP-01 to LIB-REP-05)."""

from __future__ import annotations

import calendar
import datetime
from collections.abc import Container, Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.models import AuditEntry
from lms.catalog.models import Book, Copy
from lms.catalog.status import ALLOWED_TRANSITIONS
from lms.core.calendar import working_days_between
from lms.core.clock import LOCAL_TZ
from lms.core.money import ZERO, format_amount
from lms.core.pagination import PageParams
from lms.fines.models import Fee, Payment, PaymentAllocation
from lms.fines.service import late_fee_amount
from lms.loans.models import Loan
from lms.members.models import Member
from lms.reports.csv_format import to_csv
from lms.reports.schemas import (
    InventoryItemOut,
    MonthlySummaryOut,
    MostBorrowedItemOut,
    OverdueItemOut,
)
from lms.reservations.models import Reservation

__all__ = [
    "inventory",
    "monthly_summary",
    "month_range",
    "most_borrowed",
    "overdue_items",
    "overdue_total",
    "to_csv",
]

# Order of section 8.2.
STATUS_ORDER = ("available", "on_loan", "on_hold", "in_transfer", "damaged", "lost", "withdrawn")
assert set(STATUS_ORDER) == set(ALLOWED_TRANSITIONS)


# --- LIB-REP-01 -----------------------------------------------------------------


def most_borrowed(
    db: Session, first: datetime.date, last: datetime.date, branch_id: int | None, limit: int
) -> list[MostBorrowedItemOut]:
    loan_count = sa.func.count(Loan.id)
    stmt = (
        sa.select(Book.id, Book.title, Book.isbn, loan_count.label("loan_count"))
        .join(Copy, Copy.book_id == Book.id)
        .join(Loan, Loan.copy_id == Copy.id)
        .where(Loan.loan_date >= first, Loan.loan_date <= last)
        .group_by(Book.id)
        .order_by(loan_count.desc(), Book.title_key, Book.id)
        .limit(limit)
    )
    if branch_id is not None:
        stmt = stmt.where(Loan.branch_id == branch_id)
    return [
        MostBorrowedItemOut(rank=rank, book_id=book_id, title=title, isbn=isbn, loan_count=count)
        for rank, (book_id, title, isbn, count) in enumerate(db.execute(stmt), start=1)
    ]


# --- LIB-REP-02 -----------------------------------------------------------------


def _overdue_where(today: datetime.date, branch_id: int | None) -> list[sa.ColumnElement[bool]]:
    conditions = [Loan.status == "open", Loan.due_date < today]
    if branch_id is not None:
        conditions.append(Loan.branch_id == branch_id)
    return conditions


def overdue_total(
    db: Session, today: datetime.date, holidays: Container[datetime.date], branch_id: int | None
) -> tuple[int, Decimal]:
    """Number of matching loans and the sum of their accrued late fees (all pages)."""
    groups = db.execute(
        sa.select(Loan.due_date, Loan.daily_fee, sa.func.count(Loan.id))
        .where(*_overdue_where(today, branch_id))
        .group_by(Loan.due_date, Loan.daily_fee)
    )
    count = 0
    total = ZERO
    for due_date, daily_fee, n in groups:
        count += n
        total += n * late_fee_amount(working_days_between(due_date, today, holidays), daily_fee)
    return count, total


def overdue_items(
    db: Session,
    today: datetime.date,
    holidays: Container[datetime.date],
    branch_id: int | None,
    page: PageParams | None,
) -> list[OverdueItemOut]:
    """Overdue loans ordered by due date, then loan id; all of them when ``page`` is ``None``."""
    stmt = (
        sa.select(Loan, Member, Book, Copy.barcode)
        .join(Member, Member.id == Loan.member_id)
        .join(Copy, Copy.id == Loan.copy_id)
        .join(Book, Book.id == Copy.book_id)
        .where(*_overdue_where(today, branch_id))
        .order_by(Loan.due_date, Loan.id)
    )
    if page is not None:
        stmt = stmt.limit(page.page_size).offset(page.offset)
    late_days_by_due_date: dict[datetime.date, int] = {}
    items = []
    for loan, member, book, barcode in db.execute(stmt):
        if loan.due_date not in late_days_by_due_date:
            late_days_by_due_date[loan.due_date] = working_days_between(loan.due_date, today, holidays)
        late_days = late_days_by_due_date[loan.due_date]
        items.append(
            OverdueItemOut(
                loan_id=loan.id,
                member_id=member.id,
                member_no=member.member_no,
                member_name=member.full_name,
                book_id=book.id,
                title=book.title,
                copy_barcode=barcode,
                due_date=loan.due_date.isoformat(),
                late_days=late_days,
                accrued_late_fee=format_amount(late_fee_amount(late_days, loan.daily_fee)),
            )
        )
    return items


# --- LIB-REP-03 -----------------------------------------------------------------


def month_range(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    return datetime.date(year, month, 1), datetime.date(year, month, calendar.monthrange(year, month)[1])


@dataclass(frozen=True)
class _Period:
    """A calendar month, as inclusive local dates and as the local date-times ``[start, end)``."""

    first: datetime.date
    last: datetime.date
    start: datetime.datetime
    end: datetime.datetime

    @classmethod
    def of_month(cls, year: int, month: int) -> _Period:
        first, last = month_range(year, month)
        return cls(
            first=first,
            last=last,
            start=datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ),
            end=datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ),
        )

    def date_in(self, column: sa.ColumnElement[Any]) -> sa.ColumnElement[bool]:
        return sa.and_(column >= self.first, column <= self.last)

    def at_in(self, column: sa.ColumnElement[Any]) -> sa.ColumnElement[bool]:
        return sa.and_(column >= self.start, column < self.end)


def _count(db: Session, stmt: sa.Select[Any]) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0


def _sum(values: Iterable[Decimal]) -> Decimal:
    return sum(values, ZERO)


def _new_members_query(period: _Period, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Member.id).where(period.date_in(Member.membership_start))
    if branch_id is not None:
        stmt = stmt.where(Member.home_branch_id == branch_id)
    return stmt


def _loans_created_query(period: _Period, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Loan.id).where(period.date_in(Loan.loan_date))
    if branch_id is not None:
        stmt = stmt.where(Loan.branch_id == branch_id)
    return stmt


def _loans_returned_query(period: _Period, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Loan.id).where(Loan.status == "returned", period.date_in(Loan.returned_on))
    if branch_id is not None:
        stmt = stmt.where(Loan.return_branch_id == branch_id)
    return stmt


def _loans_lost_query(period: _Period, branch_id: int | None) -> sa.Select[Any]:
    stmt = (
        sa.select(Loan.id)
        .join(AuditEntry, sa.and_(AuditEntry.entity_type == "loan", AuditEntry.entity_id == Loan.id))
        .where(Loan.status == "lost", AuditEntry.event == "loan_lost", period.at_in(AuditEntry.at))
    )
    if branch_id is not None:
        stmt = stmt.where(Loan.branch_id == branch_id)
    return stmt


def _reservations_query(period: _Period, branch_id: int | None, status: str | None) -> sa.Select[Any]:
    """Reservations created in the period (``status`` is ``None``) or closed in it with ``status``."""
    stmt = sa.select(Reservation.id)
    if status is None:
        stmt = stmt.where(period.at_in(Reservation.created_at))
    else:
        stmt = stmt.where(Reservation.status == status, period.at_in(Reservation.closed_at))
    if branch_id is not None:
        stmt = stmt.where(Reservation.pickup_branch_id == branch_id)
    return stmt


# With a branch, the branch of the related loan counts and fees without a loan are excluded.


def _fees_created_amounts(period: _Period, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Fee.amount).where(period.date_in(Fee.created_on))
    if branch_id is not None:
        stmt = stmt.join(Loan, Loan.id == Fee.loan_id).where(Loan.branch_id == branch_id)
    return stmt


def _fees_waived_amounts(period: _Period, branch_id: int | None) -> sa.Select[Any]:
    stmt = sa.select(Fee.amount, Fee.paid_amount).where(Fee.status == "waived", period.at_in(Fee.waived_at))
    if branch_id is not None:
        stmt = stmt.join(Loan, Loan.id == Fee.loan_id).where(Loan.branch_id == branch_id)
    return stmt


def _payment_amounts(period: _Period, branch_id: int | None) -> sa.Select[Any]:
    if branch_id is None:
        return sa.select(Payment.amount).where(period.at_in(Payment.paid_at))
    return (
        sa.select(PaymentAllocation.amount)
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .join(Fee, Fee.id == PaymentAllocation.fee_id)
        .join(Loan, Loan.id == Fee.loan_id)
        .where(Loan.branch_id == branch_id, period.at_in(Payment.paid_at))
    )


def monthly_summary(db: Session, year: int, month: int, branch_id: int | None) -> MonthlySummaryOut:
    period = _Period.of_month(year, month)
    waived = db.execute(_fees_waived_amounts(period, branch_id))
    return MonthlySummaryOut(
        year=year,
        month=month,
        branch_id=branch_id,
        new_members=_count(db, _new_members_query(period, branch_id)),
        loans_created=_count(db, _loans_created_query(period, branch_id)),
        loans_returned=_count(db, _loans_returned_query(period, branch_id)),
        loans_lost=_count(db, _loans_lost_query(period, branch_id)),
        reservations_created=_count(db, _reservations_query(period, branch_id, None)),
        reservations_fulfilled=_count(db, _reservations_query(period, branch_id, "fulfilled")),
        reservations_expired=_count(db, _reservations_query(period, branch_id, "expired")),
        fees_created=format_amount(_sum(db.scalars(_fees_created_amounts(period, branch_id)))),
        payments_received=format_amount(_sum(db.scalars(_payment_amounts(period, branch_id)))),
        fees_waived=format_amount(_sum(amount - paid for amount, paid in waived)),
    )


# --- LIB-REP-04 -----------------------------------------------------------------


def inventory(db: Session, branch_id: int | None) -> list[InventoryItemOut]:
    """Copy counts per branch and status; branch-less copies last, statuses in ``STATUS_ORDER``."""
    stmt = sa.select(Copy.current_branch_id, Copy.status, sa.func.count(Copy.id)).group_by(
        Copy.current_branch_id, Copy.status
    )
    if branch_id is not None:
        stmt = stmt.where(Copy.current_branch_id == branch_id)
    rows = sorted(
        db.execute(stmt),
        key=lambda r: (r[0] is None, r[0] or 0, STATUS_ORDER.index(r[1])),
    )
    return [InventoryItemOut(branch_id=b, status=s, copies=n) for b, s, n in rows]
