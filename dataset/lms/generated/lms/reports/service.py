"""Business logic of module 10: reports (LIB-REP-01 to LIB-REP-05)."""

from __future__ import annotations

import calendar
import csv
import datetime
import functools
import io
from collections.abc import Container, Iterable, Sequence
from decimal import Decimal
from typing import Any, NamedTuple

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
from lms.reports.schemas import (
    InventoryItemOut,
    MonthlySummaryOut,
    MostBorrowedItemOut,
    OverdueItemOut,
)
from lms.reservations.models import Reservation

# Order of section 8.2.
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

# STATUS_ORDER must list exactly the copy statuses known to the catalog.
if set(STATUS_ORDER) != set(ALLOWED_TRANSITIONS):
    raise RuntimeError("STATUS_ORDER does not match the copy statuses of lms.catalog.status")


def _bounds(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """Local date-times ``[start, end)`` covering the inclusive dates ``first`` to ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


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
    stmt = _restrict_branch(stmt, Loan.branch_id, branch_id)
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
    ).all()
    count = sum(n for _due_date, _daily_fee, n in groups)
    total = sum(
        (
            n * late_fee_amount(working_days_between(due_date, today, holidays), daily_fee)
            for due_date, daily_fee, n in groups
        ),
        ZERO,
    )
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

    @functools.cache
    def late_days_for(due_date: datetime.date) -> int:
        return working_days_between(due_date, today, holidays)

    return [
        _overdue_item(loan, member, book, barcode, late_days_for(loan.due_date))
        for loan, member, book, barcode in db.execute(stmt)
    ]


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


# --- LIB-REP-03 -----------------------------------------------------------------


def month_range(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    return datetime.date(year, month, 1), datetime.date(year, month, calendar.monthrange(year, month)[1])


def _count(db: Session, stmt: sa.Select[Any]) -> int:
    """Number of rows the select returns, counted in the database as a subquery."""
    return db.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0


def _restrict_branch(stmt: sa.Select[Any], column: sa.ColumnElement[Any], branch_id: int | None) -> sa.Select[Any]:
    """Limit ``stmt`` to rows whose ``column`` equals ``branch_id``; unchanged without a branch."""
    if branch_id is None:
        return stmt
    return stmt.where(column == branch_id)


def _in_month(column: sa.ColumnElement[Any], first: datetime.date, last: datetime.date) -> sa.ColumnElement[bool]:
    """Condition: the date ``column`` lies in the inclusive range ``first`` to ``last``."""
    return sa.and_(column >= first, column <= last)


def _at_in_month(
    column: sa.ColumnElement[Any], start: datetime.datetime, end: datetime.datetime
) -> sa.ColumnElement[bool]:
    """Condition: the date-time ``column`` lies in ``[start, end)``."""
    return sa.and_(column >= start, column < end)


class _MemberQueries(NamedTuple):
    new_members: sa.Select[Any]


class _LoanQueries(NamedTuple):
    created: sa.Select[Any]
    returned: sa.Select[Any]
    lost: sa.Select[Any]


class _ReservationQueries(NamedTuple):
    created: sa.Select[Any]
    fulfilled: sa.Select[Any]
    expired: sa.Select[Any]


class _MoneyQueries(NamedTuple):
    fees: sa.Select[Any]
    waived: sa.Select[Any]
    payments: sa.Select[Any]


def _member_queries(first: datetime.date, last: datetime.date, branch_id: int | None) -> _MemberQueries:
    new_members = sa.select(Member.id).where(_in_month(Member.membership_start, first, last))
    return _MemberQueries(_restrict_branch(new_members, Member.home_branch_id, branch_id))


def _loan_queries(
    first: datetime.date,
    last: datetime.date,
    start: datetime.datetime,
    end: datetime.datetime,
    branch_id: int | None,
) -> _LoanQueries:
    created = sa.select(Loan.id).where(_in_month(Loan.loan_date, first, last))
    returned = sa.select(Loan.id).where(Loan.status == "returned", _in_month(Loan.returned_on, first, last))
    lost = (
        sa.select(Loan.id)
        .join(AuditEntry, sa.and_(AuditEntry.entity_type == "loan", AuditEntry.entity_id == Loan.id))
        .where(Loan.status == "lost", AuditEntry.event == "loan_lost", _at_in_month(AuditEntry.at, start, end))
    )
    return _LoanQueries(
        created=_restrict_branch(created, Loan.branch_id, branch_id),
        returned=_restrict_branch(returned, Loan.return_branch_id, branch_id),
        lost=_restrict_branch(lost, Loan.branch_id, branch_id),
    )


def _reservation_queries(start: datetime.datetime, end: datetime.datetime, branch_id: int | None) -> _ReservationQueries:
    created = sa.select(Reservation.id).where(_at_in_month(Reservation.created_at, start, end))
    fulfilled = sa.select(Reservation.id).where(
        Reservation.status == "fulfilled", _at_in_month(Reservation.closed_at, start, end)
    )
    expired = sa.select(Reservation.id).where(
        Reservation.status == "expired", _at_in_month(Reservation.closed_at, start, end)
    )
    return _ReservationQueries(
        created=_restrict_branch(created, Reservation.pickup_branch_id, branch_id),
        fulfilled=_restrict_branch(fulfilled, Reservation.pickup_branch_id, branch_id),
        expired=_restrict_branch(expired, Reservation.pickup_branch_id, branch_id),
    )


def _money_queries(
    first: datetime.date,
    last: datetime.date,
    start: datetime.datetime,
    end: datetime.datetime,
    branch_id: int | None,
) -> _MoneyQueries:
    """Amount queries. With a branch, the branch of the related loan counts and fees without a loan are excluded."""
    fees = sa.select(Fee.amount).where(_in_month(Fee.created_on, first, last))
    waived = sa.select(Fee.amount, Fee.paid_amount).where(
        Fee.status == "waived", _at_in_month(Fee.waived_at, start, end)
    )
    if branch_id is None:
        payments = sa.select(Payment.amount).where(_at_in_month(Payment.paid_at, start, end))
        return _MoneyQueries(fees, waived, payments)
    payments = (
        sa.select(PaymentAllocation.amount)
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .join(Fee, Fee.id == PaymentAllocation.fee_id)
        .join(Loan, Loan.id == Fee.loan_id)
        .where(_at_in_month(Payment.paid_at, start, end))
    )
    return _MoneyQueries(
        fees=_restrict_branch(fees.join(Loan, Loan.id == Fee.loan_id), Loan.branch_id, branch_id),
        waived=_restrict_branch(waived.join(Loan, Loan.id == Fee.loan_id), Loan.branch_id, branch_id),
        payments=_restrict_branch(payments, Loan.branch_id, branch_id),
    )


def monthly_summary(db: Session, year: int, month: int, branch_id: int | None) -> MonthlySummaryOut:
    first, last = month_range(year, month)
    start, end = _bounds(first, last)
    members = _member_queries(first, last, branch_id)
    loans = _loan_queries(first, last, start, end, branch_id)
    reservations = _reservation_queries(start, end, branch_id)
    money = _money_queries(first, last, start, end, branch_id)

    return MonthlySummaryOut(
        year=year,
        month=month,
        branch_id=branch_id,
        new_members=_count(db, members.new_members),
        loans_created=_count(db, loans.created),
        loans_returned=_count(db, loans.returned),
        loans_lost=_count(db, loans.lost),
        reservations_created=_count(db, reservations.created),
        reservations_fulfilled=_count(db, reservations.fulfilled),
        reservations_expired=_count(db, reservations.expired),
        fees_created=format_amount(sum(db.scalars(money.fees), ZERO)),
        payments_received=format_amount(sum(db.scalars(money.payments), ZERO)),
        fees_waived=format_amount(sum((amount - paid for amount, paid in db.execute(money.waived)), ZERO)),
    )


# --- LIB-REP-04 -----------------------------------------------------------------


def _inventory_sort_key(row: tuple[int | None, str, int]) -> tuple[bool, int, int]:
    """Order by branch id (no branch last), then by status in the order of section 8.2."""
    branch, status, _copies = row
    return branch is None, branch or 0, STATUS_ORDER.index(status)


def inventory(db: Session, branch_id: int | None) -> list[InventoryItemOut]:
    stmt = sa.select(Copy.current_branch_id, Copy.status, sa.func.count(Copy.id)).group_by(
        Copy.current_branch_id, Copy.status
    )
    stmt = _restrict_branch(stmt, Copy.current_branch_id, branch_id)
    rows = list(db.execute(stmt))
    rows.sort(key=_inventory_sort_key)
    return [InventoryItemOut(branch_id=b, status=s, copies=n) for b, s, n in rows]


# --- LIB-REP-05 -----------------------------------------------------------------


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
