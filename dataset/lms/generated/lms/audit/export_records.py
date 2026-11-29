"""Records of the JSON dataset (section 22.1); the CSV export builds on them."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.exchange_schemas import FORMAT_VERSION
from lms.branches.models import Branch
from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.core.money import format_amount
from lms.loans.models import Loan
from lms.members.models import Member

Records = list[dict[str, Any]]


def _date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def branch_records(db: Session) -> Records:
    return [
        {"id": b.id, "code": b.code, "name": b.name, "address": b.address, "is_active": b.is_active}
        for b in db.scalars(sa.select(Branch).order_by(Branch.id))
    ]


def author_records(db: Session) -> Records:
    return [{"id": a.id, "name": a.name} for a in db.scalars(sa.select(Author).order_by(Author.id))]


def publisher_records(db: Session) -> Records:
    return [{"id": p.id, "name": p.name} for p in db.scalars(sa.select(Publisher).order_by(Publisher.id))]


def _author_ids(db: Session) -> dict[int, list[int]]:
    result: dict[int, list[int]] = {}
    rows = db.execute(
        sa.select(BookAuthor.book_id, BookAuthor.author_id).order_by(BookAuthor.book_id, BookAuthor.position)
    )
    for book_id, author_id in rows:
        result.setdefault(book_id, []).append(author_id)
    return result


def book_records(db: Session) -> Records:
    author_ids = _author_ids(db)
    return [
        {
            "id": b.id,
            "isbn": b.isbn,
            "title": b.title,
            "subtitle": b.subtitle,
            "author_ids": author_ids.get(b.id, []),
            "publisher_id": b.publisher_id,
            "publication_year": b.publication_year,
            "language": b.language,
            "classification": b.classification,
        }
        for b in db.scalars(sa.select(Book).order_by(Book.id))
    ]


def copy_records(db: Session) -> Records:
    return [
        {
            "id": c.id,
            "book_id": c.book_id,
            "barcode": c.barcode,
            "home_branch_id": c.home_branch_id,
            "current_branch_id": c.current_branch_id,
            "price": format_amount(c.price),
            "status": c.status,
            "acquired_on": _date(c.acquired_on),
            "shelf_location": c.shelf_location,
        }
        for c in db.scalars(sa.select(Copy).order_by(Copy.id))
    ]


def member_records(db: Session) -> Records:
    return [
        {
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
        for m in db.scalars(sa.select(Member).order_by(Member.id))
    ]


def loan_records(db: Session) -> Records:
    return [
        {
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
        for ln in db.scalars(sa.select(Loan).order_by(Loan.id))
    ]


def build_document(db: Session) -> dict[str, Any]:
    """The dataset of section 22.1."""
    return {
        "format_version": FORMAT_VERSION,
        "branches": branch_records(db),
        "authors": author_records(db),
        "publishers": publisher_records(db),
        "books": book_records(db),
        "copies": copy_records(db),
        "members": member_records(db),
        "loans": loan_records(db),
    }
