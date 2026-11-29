"""CSV export (LIB-IO-12 to LIB-IO-14): the dataset records plus derived columns."""

from __future__ import annotations

from collections.abc import Callable

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.export_records import (
    Records,
    book_records,
    branch_records,
    copy_records,
    loan_records,
    member_records,
)
from lms.catalog.models import Author, BookAuthor, Publisher
from lms.loans.models import Loan
from lms.reports.service import to_csv

# Columns of the CSV files (section 22.2).
CSV_COLUMNS: dict[str, tuple[str, ...]] = {
    "branches": ("id", "code", "name", "address", "is_active"),
    "books": (
        "id", "isbn", "title", "subtitle", "authors", "publisher", "publication_year", "language", "classification",
    ),
    "copies": (
        "id", "book_id", "barcode", "home_branch_id", "current_branch_id", "price", "status", "acquired_on",
        "shelf_location",
    ),
    "members": (
        "id", "member_no", "full_name", "email", "phone", "membership_type", "university_id", "home_branch_id",
        "status", "membership_start", "valid_until",
    ),
    "loans": (
        "id", "copy_id", "member_id", "branch_id", "loan_date", "due_date", "renewal_count", "status", "returned_on",
        "return_branch_id", "late_days",
    ),
}

CSV_ENTITIES = tuple(CSV_COLUMNS)


def _csv_books(db: Session) -> Records:
    names: dict[int, list[str]] = {}
    rows = db.execute(
        sa.select(BookAuthor.book_id, Author.name)
        .join(Author, Author.id == BookAuthor.author_id)
        .order_by(BookAuthor.book_id, BookAuthor.position)
    )
    for book_id, name in rows:
        names.setdefault(book_id, []).append(name)
    publishers = {p.id: p.name for p in db.scalars(sa.select(Publisher))}
    return [
        {**row, "authors": "; ".join(names.get(row["id"], [])), "publisher": publishers[row["publisher_id"]]}
        for row in book_records(db)
    ]


def _csv_members(db: Session) -> Records:
    return [{**row, "member_no": f"M{row['id']:06d}"} for row in member_records(db)]


def _csv_loans(db: Session) -> Records:
    late_days = {loan_id: late for loan_id, late in db.execute(sa.select(Loan.id, Loan.late_days))}
    return [{**row, "late_days": late_days[row["id"]]} for row in loan_records(db)]


_CSV_ROWS: dict[str, Callable[[Session], Records]] = {
    "branches": branch_records,
    "books": _csv_books,
    "copies": copy_records,
    "members": _csv_members,
    "loans": _csv_loans,
}


def build_csv(db: Session, entity: str) -> str:
    """CSV text of ``entity`` (one of ``CSV_ENTITIES``), rows ordered by ``id``."""
    return to_csv(CSV_COLUMNS[entity], _CSV_ROWS[entity](db))
