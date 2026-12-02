"""Export of the JSON dataset and CSV files (LIB-IO-07 to LIB-IO-09, LIB-IO-12 to LIB-IO-14)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.exchange_schemas import FORMAT_VERSION, LISTS
from lms.audit.service import record
from lms.branches.models import Branch
from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.core.money import format_amount
from lms.loans.models import Loan
from lms.members.models import Member
from lms.reports.service import to_csv

CSV_ENTITIES = ("branches", "books", "copies", "members", "loans")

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


def _date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _member_no(member_id: int) -> str:
    return f"M{member_id:06d}"


# The exported fields of every entity (section 22.1), and the fields that need formatting.
_FIELDS: dict[str, tuple[str, ...]] = {
    "branches": ("id", "code", "name", "address", "is_active"),
    "authors": ("id", "name"),
    "publishers": ("id", "name"),
    "books": (
        "id", "isbn", "title", "subtitle", "author_ids", "publisher_id", "publication_year", "language",
        "classification",
    ),
    "copies": (
        "id", "book_id", "barcode", "home_branch_id", "current_branch_id", "price", "status", "acquired_on",
        "shelf_location",
    ),
    "members": (
        "id", "full_name", "email", "phone", "membership_type", "university_id", "home_branch_id", "status",
        "membership_start", "valid_until",
    ),
    "loans": (
        "id", "copy_id", "member_id", "branch_id", "loan_date", "due_date", "renewal_count", "status", "returned_on",
        "return_branch_id",
    ),
}
_FORMATS: dict[str, Callable[[Any], Any]] = {
    "price": format_amount,
    "acquired_on": _date,
    "membership_start": _date,
    "valid_until": _date,
    "loan_date": _date,
    "due_date": _date,
    "returned_on": _date,
}
_MODELS: dict[str, Any] = {
    "branches": Branch,
    "authors": Author,
    "publishers": Publisher,
    "books": Book,
    "copies": Copy,
    "members": Member,
    "loans": Loan,
}


def _row(obj: Any, fields: tuple[str, ...], computed: dict[str, Callable[[Any], Any]]) -> dict[str, Any]:
    """``fields`` of ``obj``; a field in ``computed`` is derived from ``obj``, one in ``_FORMATS`` is formatted."""
    row: dict[str, Any] = {}
    for field in fields:
        if field in computed:
            row[field] = computed[field](obj)
        elif field in _FORMATS:
            row[field] = _FORMATS[field](getattr(obj, field))
        else:
            row[field] = getattr(obj, field)
    return row


def _rows(
    db: Session,
    entity: str,
    extra_fields: tuple[str, ...] = (),
    computed: dict[str, Callable[[Any], Any]] | None = None,
) -> list[dict[str, Any]]:
    """The rows of ``entity`` ordered by ``id``; ``extra_fields`` are exported in addition to its fields."""
    model = _MODELS[entity]
    fields = _FIELDS[entity] + extra_fields
    return [_row(obj, fields, computed or {}) for obj in db.scalars(sa.select(model).order_by(model.id))]


def _author_ids(db: Session) -> dict[int, list[int]]:
    result: dict[int, list[int]] = {}
    rows = db.execute(
        sa.select(BookAuthor.book_id, BookAuthor.author_id).order_by(BookAuthor.book_id, BookAuthor.position)
    )
    for book_id, author_id in rows:
        result.setdefault(book_id, []).append(author_id)
    return result


def _books(db: Session) -> list[dict[str, Any]]:
    author_ids = _author_ids(db)
    return _rows(db, "books", computed={"author_ids": lambda book: author_ids.get(book.id, [])})


def build_document(db: Session) -> dict[str, Any]:
    """The dataset of section 22.1."""
    document: dict[str, Any] = {"format_version": FORMAT_VERSION}
    for entity in LISTS:
        document[entity] = _books(db) if entity == "books" else _rows(db, entity)
    return document


def _csv_books(db: Session) -> list[dict[str, Any]]:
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
        for row in _books(db)
    ]


def _csv_members(db: Session) -> list[dict[str, Any]]:
    return _rows(db, "members", ("member_no",), {"member_no": lambda member: _member_no(member.id)})


def _csv_loans(db: Session) -> list[dict[str, Any]]:
    return _rows(db, "loans", ("late_days",))


_CSV_ROWS: dict[str, Callable[[Session], list[dict[str, Any]]]] = {
    "branches": lambda db: _rows(db, "branches"),
    "books": _csv_books,
    "copies": lambda db: _rows(db, "copies"),
    "members": _csv_members,
    "loans": _csv_loans,
}


def build_csv(db: Session, entity: str) -> str:
    """CSV text of ``entity`` (one of ``CSV_ENTITIES``), rows ordered by ``id``."""
    return to_csv(CSV_COLUMNS[entity], _CSV_ROWS[entity](db))


def record_export(db: Session, now: datetime.datetime, actor_user_id: int | None, entity: str) -> None:
    """LIB-IO-09."""
    record(
        db,
        at=now,
        event="data_exported",
        actor_user_id=actor_user_id,
        entity_type="dataset",
        entity_id=None,
        details={"entity": entity},
    )
