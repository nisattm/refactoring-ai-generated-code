"""Export of the JSON dataset and CSV files (LIB-IO-07 to LIB-IO-09, LIB-IO-12 to LIB-IO-14)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.exchange_schemas import FORMAT_VERSION
from lms.audit.service import ENTITY_DATASET, EVENT_DATA_EXPORTED, record
from lms.branches.models import Branch
from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.core.money import format_amount
from lms.loans.models import Loan
from lms.members.models import Member
from lms.reports.service import to_csv

# Copy statuses that the exchange format of 22.1 does not have, and the status that stands for them.
_STATUS_IN_DATASET = {"in_repair": "damaged", "missing": "lost"}


def _date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _rows(db: Session, model: Any) -> Any:
    """All rows of ``model``, ordered by ``id``."""
    return db.scalars(sa.select(model).order_by(model.id))


def _book_authors(db: Session) -> dict[int, list[tuple[int, str]]]:
    """``(author id, author name)`` pairs of every book, in author order."""
    result: dict[int, list[tuple[int, str]]] = {}
    rows = db.execute(
        sa.select(BookAuthor.book_id, Author.id, Author.name)
        .join(Author, Author.id == BookAuthor.author_id)
        .order_by(BookAuthor.book_id, BookAuthor.position)
    )
    for book_id, author_id, name in rows:
        result.setdefault(book_id, []).append((author_id, name))
    return result


def _branch_row(b: Branch) -> dict[str, Any]:
    return {"id": b.id, "code": b.code, "name": b.name, "address": b.address, "is_active": b.is_active}


def _book_row(b: Book, authors: list[tuple[int, str]]) -> dict[str, Any]:
    return {
        "id": b.id,
        "isbn": b.isbn,
        "title": b.title,
        "subtitle": b.subtitle,
        "author_ids": [author_id for author_id, _ in authors],
        "publisher_id": b.publisher_id,
        "publication_year": b.publication_year,
        "language": b.language,
        "classification": b.classification,
    }


def _copy_row(c: Copy) -> dict[str, Any]:
    return {
        "id": c.id,
        "book_id": c.book_id,
        "barcode": c.barcode,
        "home_branch_id": c.home_branch_id,
        "current_branch_id": c.current_branch_id,
        "price": format_amount(c.price),
        "status": _STATUS_IN_DATASET.get(c.status, c.status),  # LIB-PRE-39, LIB-INV-33
        "acquired_on": _date(c.acquired_on),
        "shelf_location": c.shelf_location,
    }


def _member_row(m: Member) -> dict[str, Any]:
    return {
        "id": m.id,
        "full_name": m.full_name,
        "email": m.email,
        "phone": m.phone,
        "membership_type": m.membership_type,
        "university_id": m.university_id,
        "home_branch_id": m.home_branch_id,
        "status": m.status,
        "membership_start": _date(m.membership_start),
        "valid_until": _date(m.valid_until),
    }


def _loan_row(ln: Loan) -> dict[str, Any]:
    return {
        "id": ln.id,
        "copy_id": ln.copy_id,
        "member_id": ln.member_id,
        "branch_id": ln.branch_id,
        "loan_date": _date(ln.loan_date),
        "due_date": _date(ln.due_date),
        "renewal_count": ln.renewal_count,
        "status": ln.status,
        "returned_on": _date(ln.returned_on),
        "return_branch_id": ln.return_branch_id,
    }


def _branches(db: Session) -> list[dict[str, Any]]:
    return [_branch_row(b) for b in _rows(db, Branch)]


def _authors(db: Session) -> list[dict[str, Any]]:
    return [{"id": a.id, "name": a.name} for a in _rows(db, Author)]


def _publishers(db: Session) -> list[dict[str, Any]]:
    return [{"id": p.id, "name": p.name} for p in _rows(db, Publisher)]


def _books(db: Session) -> list[dict[str, Any]]:
    authors = _book_authors(db)
    return [_book_row(b, authors.get(b.id, [])) for b in _rows(db, Book)]


def _copies(db: Session) -> list[dict[str, Any]]:
    return [_copy_row(c) for c in _rows(db, Copy)]


def _members(db: Session) -> list[dict[str, Any]]:
    return [_member_row(m) for m in _rows(db, Member)]


def _loans(db: Session) -> list[dict[str, Any]]:
    return [_loan_row(ln) for ln in _rows(db, Loan)]


def build_document(db: Session) -> dict[str, Any]:
    """The dataset of section 22.1."""
    return {
        "format_version": FORMAT_VERSION,
        "branches": _branches(db),
        "authors": _authors(db),
        "publishers": _publishers(db),
        "books": _books(db),
        "copies": _copies(db),
        "members": _members(db),
        "loans": _loans(db),
    }


def _csv_books(db: Session) -> list[dict[str, Any]]:
    authors = _book_authors(db)
    publishers = {p.id: p.name for p in _rows(db, Publisher)}
    return [
        {
            **_book_row(b, authors.get(b.id, [])),
            "authors": "; ".join(name for _, name in authors.get(b.id, [])),
            "publisher": publishers[b.publisher_id],
        }
        for b in _rows(db, Book)
    ]


def _csv_members(db: Session) -> list[dict[str, Any]]:
    return [{**_member_row(m), "member_no": f"M{m.id:06d}"} for m in _rows(db, Member)]


def _csv_loans(db: Session) -> list[dict[str, Any]]:
    return [{**_loan_row(ln), "late_days": ln.late_days} for ln in _rows(db, Loan)]


class _CsvEntity(NamedTuple):
    """The columns of a CSV file (section 22.2) and the builder of its rows."""

    columns: tuple[str, ...]
    rows: Callable[[Session], list[dict[str, Any]]]


_CSV: dict[str, _CsvEntity] = {
    "branches": _CsvEntity(("id", "code", "name", "address", "is_active"), _branches),
    "books": _CsvEntity(
        (
            "id", "isbn", "title", "subtitle", "authors", "publisher", "publication_year", "language", "classification",
        ),
        _csv_books,
    ),
    "copies": _CsvEntity(
        (
            "id", "book_id", "barcode", "home_branch_id", "current_branch_id", "price", "status", "acquired_on",
            "shelf_location",
        ),
        _copies,
    ),
    "members": _CsvEntity(
        (
            "id", "member_no", "full_name", "email", "phone", "membership_type", "university_id", "home_branch_id",
            "status", "membership_start", "valid_until",
        ),
        _csv_members,
    ),
    "loans": _CsvEntity(
        (
            "id", "copy_id", "member_id", "branch_id", "loan_date", "due_date", "renewal_count", "status",
            "returned_on", "return_branch_id", "late_days",
        ),
        _csv_loans,
    ),
}

CSV_ENTITIES = tuple(_CSV)
CSV_COLUMNS: dict[str, tuple[str, ...]] = {name: entity.columns for name, entity in _CSV.items()}


def build_csv(db: Session, entity: str) -> str:
    """CSV text of ``entity`` (one of ``CSV_ENTITIES``), rows ordered by ``id``."""
    spec = _CSV[entity]
    return to_csv(spec.columns, spec.rows(db))


def record_export(db: Session, now: datetime.datetime, actor_user_id: int | None, entity: str) -> None:
    """LIB-IO-09."""
    record(
        db,
        at=now,
        event=EVENT_DATA_EXPORTED,
        actor_user_id=actor_user_id,
        entity_type=ENTITY_DATASET,
        entity_id=None,
        details={"entity": entity},
    )
