"""Business logic of module 10: reports (LIB-REP-01 to LIB-REP-05)."""

from __future__ import annotations

import calendar
import csv
import datetime
import io
from collections.abc import Callable, Container, Iterable, Sequence
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.models import AuditEntry
from lms.catalog.models import Book, Copy
from lms.core.calendar import working_days_between
from lms.core.clock import LOCAL_TZ
from lms.core.money import ZERO, format_amount
from lms.core.pagination import PageParams
from lms.fines.models import Fee, Payment, PaymentAllocation
from lms.fines.service import late_fee_amount
from lms.loans.models import Loan
from lms.members.models import Member
from lms.reports.schemas import (
    InventoryItemOut,
    MonthlySummaryOut,
    MostBorrowedItemOut,
    OverdueItemOut,
)
from lms.reservations.models import Reservation

# Copy statuses in the order of section 8.2. This must contain exactly the statuses of
# ``lms.catalog.status.ALLOWED_TRANSITIONS``; that equality is a test-time check.
STATUS_ORDER = ("available", "on_loan", "on_hold", "in_transfer", "damaged", "lost", "withdrawn")
_STATUS_RANK = {status: rank for rank, status in enumerate(STATUS_ORDER)}


# --- Shared query building blocks -----------------------------------------------


def _bounds(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """Local date-times ``[start, end)`` covering the inclusive dates ``first`` to ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def _date_in(column: sa.ColumnElement[Any], first: datetime.date, last: datetime.date) -> sa.ColumnElement[bool]:
    """Condition: the date ``column`` lies in ``first`` to ``last`` (both inclusive)."""
    return sa.and_(column >= first, column <= last)


def _datetime_in(
    column: sa.ColumnElement[Any], start: datetime.datetime, end: datetime.datetime
) -> sa.ColumnElement[bool]:
    """Condition: the date-time ``column`` lies in ``[start, end)``."""
    return sa.and_(column >= start, column < end)


def _with_branch(stmt: sa.Select[Any], column: sa.ColumnElement[Any], branch_id: int | None) -> sa.Select[Any]:
    """Restrict ``stmt`` to rows whose ``column`` equals ``branch_id``; no filter when it is ``None``."""
    if branch_id is None:
        return stmt
    return stmt.where(column == branch_id)


def _is_open_and_overdue(today: datetime.date) -> list[sa.ColumnElement[bool]]:
    """Conditions: the loan is open and its due date is before ``today``."""
    return [Loan.status == "open", Loan.due_date < today]


def _count(db: Session, stmt: sa.Select[Any]) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0


def _sum(values: Iterable[Decimal]) -> Decimal:
    return sum(values, ZERO)


# --- LIB-REP-01 -----------------------------------------------------------------


def most_borrowed(
    db: Session, first: datetime.date, last: datetime.date, branch_id: int | None, limit: int
) -> list[MostBorrowedItemOut]:
    loan_count = sa.func.count(Loan.id)
    stmt = (
        sa.select(Book.id, Book.title, Book.isbn, loan_count.label("loan_count"))
        .join(Copy, Copy.book_id == Book.id)
        .join(Loan, Loan.copy_id == Copy.id)
        .where(_date_in(Loan.loan_date, first, last))
        .group_by(Book.id)
        .order_by(loan_count.desc(), Book.title_key, Book.id)
        .limit(limit)
    )
    stmt = _with_branch(stmt, Loan.branch_id, branch_id)
    return [
        MostBorrowedItemOut(rank=rank, book_id=book_id, title=title, isbn=isbn, loan_count=count)
        for rank, (book_id, title, isbn, count) in enumerate(db.execute(stmt), start=1)
    ]


# --- LIB-REP-02 -----------------------------------------------------------------


def _late_days_calculator(today: datetime.date, holidays: Container[datetime.date]) -> Callable[[datetime.date], int]:
    """Function giving the late days of a due date as of ``today``; results are cached per due date."""
    cache: dict[datetime.date, int] = {}

    def late_days(due_date: datetime.date) -> int:
        if due_date not in cache:
            cache[due_date] = working_days_between(due_date, today, holidays)
        return cache[due_date]

    return late_days


def _overdue_loans(today: datetime.date, branch_id: int | None, stmt: sa.Select[Any]) -> sa.Select[Any]:
    """Restrict ``stmt`` to open overdue loans, optionally of one branch."""
    return _with_branch(stmt.where(*_is_open_and_overdue(today)), Loan.branch_id, branch_id)


def _overdue_item(loan: Loan, member: Member, book: Book, barcode: str, late_days: int) -> OverdueItemOut:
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
        accrued_late_fee=format_amount(late_fee_amount(late_days, loan.daily_fee)),
    )


def overdue_total(
    db: Session, today: datetime.date, holidays: Container[datetime.date], branch_id: int | None
) -> tuple[int, Decimal]:
    """Number of matching loans and the sum of their accrued late fees (all pages)."""
    late_days_of = _late_days_calculator(today, holidays)
    groups = db.execute(
        _overdue_loans(today, branch_id, sa.select(Loan.due_date, Loan.daily_fee, sa.func.count(Loan.id))).group_by(
            Loan.due_date, Loan.daily_fee
        )
    )
    count = 0
    total = ZERO
    for due_date, daily_fee, n in groups:
        count += n
        total += n * late_fee_amount(late_days_of(due_date), daily_fee)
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
        _overdue_loans(today, branch_id, sa.select(Loan, Member, Book, Copy.barcode))
        .join(Member, Member.id == Loan.member_id)
        .join(Copy, Copy.id == Loan.copy_id)
        .join(Book, Book.id == Copy.book_id)
        .order_by(Loan.due_date, Loan.id)
    )
    if page is not None:
        stmt = stmt.limit(page.page_size).offset(page.offset)
    late_days_of = _late_days_calculator(today, holidays)
    return [
        _overdue_item(loan, member, book, barcode, late_days_of(loan.due_date))
        for loan, member, book, barcode in db.execute(stmt)
    ]


# --- LIB-REP-03 -----------------------------------------------------------------


def month_range(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    return datetime.date(year, month, 1), datetime.date(year, month, calendar.monthrange(year, month)[1])


def _member_counts(db: Session, first: datetime.date, last: datetime.date, branch_id: int | None) -> dict[str, int]:
    members = _with_branch(
        sa.select(Member.id).where(_date_in(Member.membership_start, first, last)),
        Member.home_branch_id,
        branch_id,
    )
    return {"new_members": _count(db, members)}


def _loan_counts(
    db: Session,
    first: datetime.date,
    last: datetime.date,
    start: datetime.datetime,
    end: datetime.datetime,
    branch_id: int | None,
) -> dict[str, int]:
    created = _with_branch(
        sa.select(Loan.id).where(_date_in(Loan.loan_date, first, last)), Loan.branch_id, branch_id
    )
    returned = _with_branch(
        sa.select(Loan.id).where(Loan.status == "returned", _date_in(Loan.returned_on, first, last)),
        Loan.return_branch_id,
        branch_id,
    )
    lost = _with_branch(
        sa.select(Loan.id)
        .join(AuditEntry, sa.and_(AuditEntry.entity_type == "loan", AuditEntry.entity_id == Loan.id))
        .where(Loan.status == "lost", AuditEntry.event == "loan_lost", _datetime_in(AuditEntry.at, start, end)),
        Loan.branch_id,
        branch_id,
    )
    return {
        "loans_created": _count(db, created),
        "loans_returned": _count(db, returned),
        "loans_lost": _count(db, lost),
    }


def _reservation_counts(
    db: Session, start: datetime.datetime, end: datetime.datetime, branch_id: int | None
) -> dict[str, int]:
    def closed_in_month(status: str) -> sa.Select[Any]:
        return sa.select(Reservation.id).where(
            Reservation.status == status, _datetime_in(Reservation.closed_at, start, end)
        )

    created = sa.select(Reservation.id).where(_datetime_in(Reservation.created_at, start, end))
    return {
        "reservations_created": _count(db, _with_branch(created, Reservation.pickup_branch_id, branch_id)),
        "reservations_fulfilled": _count(
            db, _with_branch(closed_in_month("fulfilled"), Reservation.pickup_branch_id, branch_id)
        ),
        "reservations_expired": _count(
            db, _with_branch(closed_in_month("expired"), Reservation.pickup_branch_id, branch_id)
        ),
    }


def _amount_totals(
    db: Session,
    first: datetime.date,
    last: datetime.date,
    start: datetime.datetime,
    end: datetime.datetime,
    branch_id: int | None,
) -> dict[str, str]:
    """Fee and payment totals. With a branch, the branch of the related loan counts and fees without a loan
    are excluded."""
    fees = sa.select(Fee.amount).where(_date_in(Fee.created_on, first, last))
    waived = sa.select(Fee.amount, Fee.paid_amount).where(Fee.status == "waived", _datetime_in(Fee.waived_at, start, end))
    if branch_id is None:
        payments = sa.select(Payment.amount).where(_datetime_in(Payment.paid_at, start, end))
    else:
        fees = _with_branch(fees.join(Loan, Loan.id == Fee.loan_id), Loan.branch_id, branch_id)
        waived = _with_branch(waived.join(Loan, Loan.id == Fee.loan_id), Loan.branch_id, branch_id)
        payments = (
            sa.select(PaymentAllocation.amount)
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .join(Fee, Fee.id == PaymentAllocation.fee_id)
            .join(Loan, Loan.id == Fee.loan_id)
            .where(Loan.branch_id == branch_id, _datetime_in(Payment.paid_at, start, end))
        )
    return {
        "fees_created": format_amount(_sum(db.scalars(fees))),
        "payments_received": format_amount(_sum(db.scalars(payments))),
        "fees_waived": format_amount(_sum(amount - paid for amount, paid in db.execute(waived))),
    }


def monthly_summary(db: Session, year: int, month: int, branch_id: int | None) -> MonthlySummaryOut:
    first, last = month_range(year, month)
    start, end = _bounds(first, last)
    return MonthlySummaryOut(
        year=year,
        month=month,
        branch_id=branch_id,
        **_member_counts(db, first, last, branch_id),
        **_loan_counts(db, first, last, start, end, branch_id),
        **_reservation_counts(db, start, end, branch_id),
        **_amount_totals(db, first, last, start, end, branch_id),
    )


# --- LIB-REP-04 -----------------------------------------------------------------


def _inventory_sort_key(row: tuple[int | None, str, int]) -> tuple[bool, int, int]:
    """Branches by id with copies without a branch last, then statuses in ``STATUS_ORDER``."""
    branch_id, status, _ = row
    return branch_id is None, branch_id or 0, _STATUS_RANK[status]


def inventory(db: Session, branch_id: int | None) -> list[InventoryItemOut]:
    stmt = sa.select(Copy.current_branch_id, Copy.status, sa.func.count(Copy.id)).group_by(
        Copy.current_branch_id, Copy.status
    )
    stmt = _with_branch(stmt, Copy.current_branch_id, branch_id)
    rows = sorted(db.execute(stmt), key=_inventory_sort_key)
    return [InventoryItemOut(branch_id=b, status=s, copies=n) for b, s, n in rows]


# --- CSV (LIB-REP-05) -----------------------------------------------------------


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def to_csv(columns: Sequence[str], rows: Iterable[dict[str, Any]]) -> str:
    """LIB-IO-13, LIB-IO-14: header row, ``\\r\\n`` line ends, RFC 4180 quoting, null as an empty field."""
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_csv_value(row[c]) for c in columns])
    return out.getvalue()
