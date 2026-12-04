"""Books and their availability (LIB-CAT-03 to LIB-CAT-06, LIB-CAT-12)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.catalog._common import audit, exists, get_or_404, in_use, require_unique
from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.catalog.schemas import (
    MIN_PUBLICATION_YEAR,
    AuthorOut,
    AvailabilityOut,
    BookOut,
    PublisherOut,
)
from lms.catalog.status import AVAILABLE, GONE_STATUSES
from lms.core.errors import Conflict, ValidationFailed, reference_not_found
from lms.core.text import normalize
from lms.core.timeutil import format_datetime
from lms.courses.usage import book_has_items
from lms.donations.usage import book_has_items as book_has_donation_items
from lms.ill.models import IllOutgoing
from lms.preservation.usage import expected_back
from lms.suggestions import usage as suggestion_usage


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
    require_unique(
        db,
        Book.id,
        Book.isbn,
        isbn,
        message="A book with this ISBN already exists",
        field="isbn",
        own_id=own_id,
    )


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
    audit(
        db,
        now,
        actor,
        "book_created",
        "book",
        book.id,
        {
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

    old = {name: _current_value(db, book, name) for name in fields}
    diff = changes(old, fields)
    for name, value in fields.items():
        if name != "author_ids":
            setattr(book, name, value)
    if "author_ids" in diff:
        _set_authors(db, book, fields["author_ids"])
    if "title" in fields:
        book.title_key = normalize(book.title)
    if diff:
        audit(db, now, actor, "book_updated", "book", book.id, diff)
    return book


def _current_value(db: Session, book: Book, name: str) -> Any:
    return book_author_ids(db, book.id) if name == "author_ids" else getattr(book, name)


# Reasons that forbid deleting a book besides its copies: (is the book used?, message).
_DELETE_BLOCKERS: tuple[tuple[Callable[[Session, int], bool], str], ...] = (
    (
        lambda db, book_id: exists(db, sa.select(IllOutgoing.id).where(IllOutgoing.book_id == book_id)),  # LIB-ILL-40
        "The book has interlibrary requests",
    ),
    (book_has_items, "The book is on a reading list"),  # module 21
    (book_has_donation_items, "The book is part of a donation"),  # LIB-DON-39
    (suggestion_usage.book_in_use, "The book is used by a purchase suggestion"),  # LIB-SUG-39
)


def delete_book(db: Session, now: datetime.datetime, actor: User, book: Book) -> None:
    """LIB-CAT-06."""
    if exists(db, sa.select(Copy.id).where(Copy.book_id == book.id)):
        raise Conflict("The book has copies", code="BOOK_HAS_COPIES", details={"id": book.id})
    for is_used, message in _DELETE_BLOCKERS:
        if is_used(db, book.id):
            raise in_use(message, book.id)
    details = {"isbn": book.isbn, "title": book.title}
    db.execute(sa.delete(BookAuthor).where(BookAuthor.book_id == book.id))
    db.delete(book)
    db.flush()
    audit(db, now, actor, "book_deleted", "book", book.id, details)


def is_lendable(db: Session, book_id: int) -> bool:
    """LIB-CAT-12."""
    return exists(db, sa.select(Copy.id).where(Copy.book_id == book_id, Copy.status.not_in(GONE_STATUSES)))


def availability(db: Session, book_id: int) -> list[AvailabilityOut]:
    """Per current branch: copies ``available`` and copies not ``lost``, ``withdrawn`` or ``missing`` (section 8.1)."""
    rows = db.execute(
        sa.select(
            Copy.current_branch_id,
            sa.func.coalesce(sa.func.sum(sa.case((Copy.status == AVAILABLE, 1), else_=0)), 0),
            sa.func.coalesce(sa.func.sum(sa.case((Copy.status.in_(GONE_STATUSES), 0), else_=1)), 0),
        )
        .where(Copy.book_id == book_id, Copy.current_branch_id.is_not(None))
        .group_by(Copy.current_branch_id)
        .order_by(Copy.current_branch_id)
    )
    result = []
    for branch_id, available_count, total in rows.all():
        back = expected_back(db, book_id, branch_id)  # LIB-PRE-33
        result.append(
            AvailabilityOut(
                branch_id=branch_id,
                available=int(available_count),
                total=int(total),
                expected_back=back.isoformat() if back is not None else None,
            )
        )
    return result


def book_out(db: Session, book: Book) -> BookOut:
    author_rows = db.execute(
        sa.select(Author.id, Author.name)
        .join(BookAuthor, BookAuthor.author_id == Author.id)
        .where(BookAuthor.book_id == book.id)
        .order_by(BookAuthor.position)
    )
    publisher = db.get(Publisher, book.publisher_id)
    assert publisher is not None
    return BookOut(
        id=book.id,
        isbn=book.isbn,
        title=book.title,
        subtitle=book.subtitle,
        authors=[AuthorOut(id=i, name=n) for i, n in author_rows],
        publisher=PublisherOut(id=publisher.id, name=publisher.name),
        publication_year=book.publication_year,
        language=book.language,
        classification=book.classification,
        created_at=format_datetime(book.created_at),
        availability=availability(db, book.id),
        open_suggestions=suggestion_usage.book_open_count(db, book.id),
    )
