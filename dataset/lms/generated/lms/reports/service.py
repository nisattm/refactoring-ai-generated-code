"""Business logic of module 10: reports (LIB-REP-01 to LIB-REP-05)."""

from __future__ import annotations

import calendar
import datetime
from collections.abc import Container, Iterable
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
from lms.reports.csvutil import to_csv
from lms.reports.schemas import (
    InventoryItemOut,
    MonthlySummaryOut,
    MostBorrowedItemOut,
    OverdueItemOut,
)
from lms.reservations.models import Reservation

__all__ = [
    "STATUS_ORDER",
    "inventory",
    "month_range",
    "monthly_summary",
    "most_borrowed",
    "overdue_items",
    "overdue_total",
    "to_csv",
]

# Status names used in the report queries.
LOAN_OPEN = "open"
LOAN_RETURNED = "returned"
LOAN_LOST = "lost"
RESERVATION_FULFILLED = "fulfilled"
RESERVATION_EXPIRED = "expired"
FEE_WAIVED = "waived"

# Copy statuses in the order of section 8.2.
STATUS_ORDER = (
    "available",
    "on_loan",
    "on_hold",
    "in_transfer",
    "damaged",
    "lost",
    "withdrawn",
    "at_partner",
    "on_reserve",
    "in_repair",
    "missing",
)
if set(STATUS_ORDER) != set(ALLOWED_TRANSITIONS):
    raise RuntimeError("STATUS_ORDER must list exactly the copy statuses defined by the catalog module")


# --- Date ranges ----------------------------------------------------------------


def _day_bounds(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """Local date-times ``[start, end)`` covering the inclusive dates ``first`` to ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def _month_bounds(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    """First and last date of the month."""
    return datetime.date(year, month, 1), datetime.date(year, month, calendar.monthrange(year, month)[1])


def month_range(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    return _month_bounds(year, month)


def _date_in_range(column: sa.ColumnElement[Any], first: datetime.date, last: datetime.date) -> sa.ColumnElement[bool]:
    """``first <= column <= last`` for a date column."""
    return sa.and_(column >= first, column <= last)


def _datetime_in_range(
    column: sa.ColumnElement[Any], start: datetime.datetime, end: datetime.datetime
) -> sa.ColumnElement[bool]:
    """``start <= column < end`` for a date-time column."""
    return sa.and_(column >= start, column < end)


def _for_branch(stmt: sa.Select[Any], column: sa.ColumnElement[Any], branch_id: int | None) -> sa.Select[Any]:
    """Restrict ``stmt`` to ``column == branch_id`` when a branch is given."""
    if branch_id is None:
        return stmt
    return stmt.where(column == branch_id)


# --- LIB-REP-01 -----------------------------------------------------------------


def most_borrowed(
    db: Session, first: datetime.date, last: datetime.date, branch_id: int | None, limit: int
) -> list[MostBorrowedItemOut]:
    loan_count = sa.func.count(Loan.id)
    stmt = (
        sa.select(Book.id, Book.title, Book.isbn, loan_count.label("loan_count"))
        .join(Copy, Copy.book_id == Book.id)
        .join(Loan, Loan.copy_id == Copy.id)
        .where(_date_in_range(Loan.loan_date, first, last))
        .group_by(Book.id)
        .order_by(loan_count.desc(), Book.title_key, Book.id)
        .limit(limit)
    )
    stmt = _for_branch(stmt, Loan.branch_id, branch_id)
    return [
        MostBorrowedItemOut(rank=rank, book_id=book_id, title=title, isbn=isbn, loan_count=count)
        for rank, (book_id, title, isbn, count) in enumerate(db.execute(stmt), start=1)
    ]


# --- LIB-REP-02 -----------------------------------------------------------------


def _overdue_where(today: datetime.date, branch_id: int | None) -> list[sa.ColumnElement[bool]]:
    conditions = [Loan.status == LOAN_OPEN, Loan.due_date < today]
    if branch_id is not None:
        conditions.append(Loan.branch_id == branch_id)
    return conditions


def _late_days(
    due_date: datetime.date,
    today: datetime.date,
    holidays: Container[datetime.date],
    cache: dict[datetime.date, int],
) -> int:
    """Working days between ``due_date`` and ``today``, memoized per due date in ``cache``."""
    if due_date not in cache:
        cache[due_date] = working_days_between(due_date, today, holidays)
    return cache[due_date]


def _accrued_fee(late_days: int, daily_fee: Decimal) -> Decimal:
    return late_fee_amount(late_days, daily_fee)


def overdue_total(
    db: Session, today: datetime.date, holidays: Container[datetime.date], branch_id: int | None
) -> tuple[int, Decimal]:
    """Number of matching loans and the sum of their accrued late fees (all pages)."""
    groups = db.execute(
        sa.select(Loan.due_date, Loan.daily_fee, sa.func.count(Loan.id))
        .where(*_overdue_where(today, branch_id))
        .group_by(Loan.due_date, Loan.daily_fee)
    )
    cache: dict[datetime.date, int] = {}
    count = 0
    total = ZERO
    for due_date, daily_fee, n in groups:
        count += n
        total += n * _accrued_fee(_late_days(due_date, today, holidays, cache), daily_fee)
    return count, total


def _overdue_stmt(today: datetime.date, branch_id: int | None, page: PageParams | None) -> sa.Select[Any]:
    """Overdue loans with member, book and copy barcode, ordered by due date, then loan id."""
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
    return stmt


def _overdue_row_out(loan: Loan, member: Member, book: Book, barcode: str, late_days: int) -> OverdueItemOut:
    return OverdueItemOut(
        loan_id=loan.id,
        member_id=member.id,
        member_no=member.member_no,
        member_name=member.full_name,
        book_id=book.id,
        title=book.title,
        copy_barcode=barcode,
        due_date=loan.due_date.isoformat(),
        late_days=late_days,
        accrued_late_fee=format_amount(_accrued_fee(late_days, loan.daily_fee)),
    )


def overdue_items(
    db: Session,
    today: datetime.date,
    holidays: Container[datetime.date],
    branch_id: int | None,
    page: PageParams | None,
) -> list[OverdueItemOut]:
    """Overdue loans ordered by due date, then loan id; all of them when ``page`` is ``None``."""
    cache: dict[datetime.date, int] = {}
    return [
        _overdue_row_out(loan, member, book, barcode, _late_days(loan.due_date, today, holidays, cache))
        for loan, member, book, barcode in db.execute(_overdue_stmt(today, branch_id, page))
    ]


# --- LIB-REP-03 -----------------------------------------------------------------


def _count(db: Session, stmt: sa.Select[Any]) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0


def _sum(values: Iterable[Decimal]) -> Decimal:
    return sum(values, ZERO)


def _member_counts(db: Session, first: datetime.date, last: datetime.date, branch_id: int | None) -> dict[str, int]:
    members = sa.select(Member.id).where(_date_in_range(Member.membership_start, first, last))
    members = _for_branch(members, Member.home_branch_id, branch_id)
    return {"new_members": _count(db, members)}


def _loan_counts(
    db: Session,
    first: datetime.date,
    last: datetime.date,
    start: datetime.datetime,
    end: datetime.datetime,
    branch_id: int | None,
) -> dict[str, int]:
    created = sa.select(Loan.id).where(_date_in_range(Loan.loan_date, first, last))
    returned = sa.select(Loan.id).where(Loan.status == LOAN_RETURNED, _date_in_range(Loan.returned_on, first, last))
    lost = (
        sa.select(Loan.id)
        .join(AuditEntry, sa.and_(AuditEntry.entity_type == "loan", AuditEntry.entity_id == Loan.id))
        .where(
            Loan.status == LOAN_LOST,
            AuditEntry.event == "loan_lost",
            _datetime_in_range(AuditEntry.at, start, end),
        )
    )
    return {
        "loans_created": _count(db, _for_branch(created, Loan.branch_id, branch_id)),
        "loans_returned": _count(db, _for_branch(returned, Loan.return_branch_id, branch_id)),
        "loans_lost": _count(db, _for_branch(lost, Loan.branch_id, branch_id)),
    }


def _reservation_counts(
    db: Session, start: datetime.datetime, end: datetime.datetime, branch_id: int | None
) -> dict[str, int]:
    created = sa.select(Reservation.id).where(_datetime_in_range(Reservation.created_at, start, end))
    fulfilled = sa.select(Reservation.id).where(
        Reservation.status == RESERVATION_FULFILLED, _datetime_in_range(Reservation.closed_at, start, end)
    )
    expired = sa.select(Reservation.id).where(
        Reservation.status == RESERVATION_EXPIRED, _datetime_in_range(Reservation.closed_at, start, end)
    )
    return {
        "reservations_created": _count(db, _for_branch(created, Reservation.pickup_branch_id, branch_id)),
        "reservations_fulfilled": _count(db, _for_branch(fulfilled, Reservation.pickup_branch_id, branch_id)),
        "reservations_expired": _count(db, _for_branch(expired, Reservation.pickup_branch_id, branch_id)),
    }


def _money_totals(
    db: Session,
    first: datetime.date,
    last: datetime.date,
    start: datetime.datetime,
    end: datetime.datetime,
    branch_id: int | None,
) -> dict[str, str]:
    """Fees created, payments received and fees waived.

    With a branch, the branch of the related loan counts and fees without a loan are excluded.
    """
    fees = sa.select(Fee.amount).where(_date_in_range(Fee.created_on, first, last))
    waived = sa.select(Fee.amount, Fee.paid_amount).where(
        Fee.status == FEE_WAIVED, _datetime_in_range(Fee.waived_at, start, end)
    )
    if branch_id is None:
        payments = sa.select(Payment.amount).where(_datetime_in_range(Payment.paid_at, start, end))
    else:
        fees = fees.join(Loan, Loan.id == Fee.loan_id)
        waived = waived.join(Loan, Loan.id == Fee.loan_id)
        payments = (
            sa.select(PaymentAllocation.amount)
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .join(Fee, Fee.id == PaymentAllocation.fee_id)
            .join(Loan, Loan.id == Fee.loan_id)
            .where(_datetime_in_range(Payment.paid_at, start, end))
        )
        fees = _for_branch(fees, Loan.branch_id, branch_id)
        waived = _for_branch(waived, Loan.branch_id, branch_id)
        payments = _for_branch(payments, Loan.branch_id, branch_id)
    return {
        "fees_created": format_amount(_sum(db.scalars(fees))),
        "payments_received": format_amount(_sum(db.scalars(payments))),
        "fees_waived": format_amount(_sum(amount - paid for amount, paid in db.execute(waived))),
    }


def monthly_summary(db: Session, year: int, month: int, branch_id: int | None) -> MonthlySummaryOut:
    first, last = _month_bounds(year, month)
    start, end = _day_bounds(first, last)
    return MonthlySummaryOut(
        year=year,
        month=month,
        branch_id=branch_id,
        **_member_counts(db, first, last, branch_id),
        **_loan_counts(db, first, last, start, end, branch_id),
        **_reservation_counts(db, start, end, branch_id),
        **_money_totals(db, first, last, start, end, branch_id),
    )


# --- LIB-REP-04 -----------------------------------------------------------------


def _inventory_sort_key(row: tuple[int | None, str, int]) -> tuple[bool, int, int]:
    """Order by branch id (copies without a branch last), then by the status order of section 8.2."""
    branch_id, status, _ = row
    return branch_id is None, branch_id or 0, STATUS_ORDER.index(status)


def inventory(db: Session, branch_id: int | None) -> list[InventoryItemOut]:
    stmt = sa.select(Copy.current_branch_id, Copy.status, sa.func.count(Copy.id)).group_by(
        Copy.current_branch_id, Copy.status
    )
    stmt = _for_branch(stmt, Copy.current_branch_id, branch_id)
    rows = sorted(((b, s, n) for b, s, n in db.execute(stmt)), key=_inventory_sort_key)
    return [InventoryItemOut(branch_id=b, status=s, copies=n) for b, s, n in rows]
