"""Books and their author lists (LIB-CAT-03 to LIB-CAT-06, LIB-CAT-12)."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.catalog.lookups import get_or_404, has_rows, is_taken
from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.catalog.schemas import MIN_PUBLICATION_YEAR
from lms.catalog.status import GONE_STATUSES
from lms.core.errors import Conflict, ValidationFailed, reference_not_found
from lms.core.text import normalize


def get_book_or_404(db: Session, book_id: int) -> Book:
    return get_or_404(db, Book, "book", book_id)


def check_publication_year(year: int, today: datetime.date) -> None:
    """Part of the request validation (422): 1450 to the current year of the clock."""
    if not MIN_PUBLICATION_YEAR <= year <= today.year:
        raise ValidationFailed.single(
            "publication_year", f"publication_year must be between {MIN_PUBLICATION_YEAR} and {today.year}"
        )


def book_author_ids(db: Session, book_id: int) -> list[int]:
    return list(
        db.scalars(sa.select(BookAuthor.author_id).where(BookAuthor.book_id == book_id).order_by(BookAuthor.position))
    )


def _require_authors(db: Session, author_ids: list[int]) -> None:
    for author_id in author_ids:
        if db.get(Author, author_id) is None:
            raise reference_not_found("author_ids", author_id)


def _require_publisher(db: Session, publisher_id: int) -> None:
    if db.get(Publisher, publisher_id) is None:
        raise reference_not_found("publisher_id", publisher_id)


def _check_unique_isbn(db: Session, isbn: str, *, own_id: int | None = None) -> None:
    if is_taken(db, Book.id, Book.isbn, isbn, own_id=own_id):
        raise Conflict("A book with this ISBN already exists", details={"field": "isbn"})


def _set_authors(db: Session, book: Book, author_ids: list[int]) -> None:
    db.execute(sa.delete(BookAuthor).where(BookAuthor.book_id == book.id))
    db.add_all(BookAuthor(book_id=book.id, author_id=a, position=i) for i, a in enumerate(author_ids))
    db.flush()


def create_book(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    isbn: str,
    title: str,
    subtitle: str | None,
    author_ids: list[int],
    publisher_id: int,
    publication_year: int,
    language: str,
    classification: str,
) -> Book:
    """LIB-CAT-03."""
    _require_authors(db, author_ids)
    _require_publisher(db, publisher_id)
    _check_unique_isbn(db, isbn)
    book = Book(
        isbn=isbn,
        title=title,
        title_key=normalize(title),
        subtitle=subtitle,
        publisher_id=publisher_id,
        publication_year=publication_year,
        language=language,
        classification=classification,
        created_at=now,
    )
    db.add(book)
    db.flush()
    _set_authors(db, book, author_ids)
    record(
        db,
        at=now,
        event="book_created",
        actor_user_id=actor.id,
        entity_type="book",
        entity_id=book.id,
        details={
            "isbn": isbn,
            "title": title,
            "subtitle": subtitle,
            "author_ids": author_ids,
            "publisher_id": publisher_id,
            "publication_year": publication_year,
            "language": language,
            "classification": classification,
        },
    )
    return book


def update_book(db: Session, now: datetime.datetime, actor: User, book: Book, fields: dict[str, Any]) -> Book:
    """LIB-CAT-05. ``fields`` holds only the fields present in the request."""
    if "author_ids" in fields:
        _require_authors(db, fields["author_ids"])
    if "publisher_id" in fields:
        _require_publisher(db, fields["publisher_id"])
    if "isbn" in fields:
        _check_unique_isbn(db, fields["isbn"], own_id=book.id)

    old = {name: book_author_ids(db, book.id) if name == "author_ids" else getattr(book, name) for name in fields}
    diff = changes(old, fields)
    for name, value in fields.items():
        if name != "author_ids":
            setattr(book, name, value)
    if "author_ids" in diff:
        _set_authors(db, book, fields["author_ids"])
    if "title" in fields:
        book.title_key = normalize(book.title)
    if diff:
        record(
            db, at=now, event="book_updated", actor_user_id=actor.id, entity_type="book", entity_id=book.id, details=diff
        )
    return book


def delete_book(db: Session, now: datetime.datetime, actor: User, book: Book) -> None:
    """LIB-CAT-06."""
    if has_rows(db, Copy.id, Copy.book_id == book.id):
        raise Conflict("The book has copies", code="BOOK_HAS_COPIES", details={"id": book.id})
    details = {"isbn": book.isbn, "title": book.title}
    db.execute(sa.delete(BookAuthor).where(BookAuthor.book_id == book.id))
    db.delete(book)
    db.flush()
    record(db, at=now, event="book_deleted", actor_user_id=actor.id, entity_type="book", entity_id=book.id, details=details)


def is_lendable(db: Session, book_id: int) -> bool:
    """LIB-CAT-12."""
    return has_rows(db, Copy.id, Copy.book_id == book_id, Copy.status.not_in(GONE_STATUSES))
