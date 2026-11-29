"""Business logic of module 10: reports (LIB-REP-01 to LIB-REP-05)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book, Copy
from lms.catalog.status import ALLOWED_TRANSITIONS
from lms.core.calendar import working_days_between
from lms.core.money import ZERO, format_amount
from lms.core.pagination import PageParams
from lms.fines.service import late_fee_amount
from lms.loans.models import Loan
from lms.members.models import Member
from lms.reports.csv_export import to_csv
from lms.reports.monthly import month_range, monthly_summary
from lms.reports.schemas import (
    InventoryItemOut,
    MostBorrowedItemOut,
    OverdueItemOut,
)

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
        items.append(_overdue_item(loan, member, book, barcode, late_days_by_due_date[loan.due_date]))
    return items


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


# --- LIB-REP-04 -----------------------------------------------------------------


def _inventory_sort_key(row: tuple[int | None, str, int]) -> tuple[bool, int, int]:
    """Branches by id with copies without a branch last, then statuses in ``STATUS_ORDER``."""
    branch_id, status, _ = row
    return branch_id is None, branch_id or 0, STATUS_ORDER.index(status)


def inventory(db: Session, branch_id: int | None) -> list[InventoryItemOut]:
    stmt = sa.select(Copy.current_branch_id, Copy.status, sa.func.count(Copy.id)).group_by(
        Copy.current_branch_id, Copy.status
    )
    if branch_id is not None:
        stmt = stmt.where(Copy.current_branch_id == branch_id)
    rows = sorted(((b, s, n) for b, s, n in db.execute(stmt)), key=_inventory_sort_key)
    return [InventoryItemOut(branch_id=b, status=s, copies=n) for b, s, n in rows]
