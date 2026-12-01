"""Authors and publishers (LIB-CAT-01)."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.lookup import not_found
from lms.catalog.models import Author, Book, BookAuthor, Publisher
from lms.core.errors import Conflict
from lms.core.text import normalize


def _has_row(db: Session, stmt: sa.Select) -> bool:
    return db.scalar(stmt.limit(1)) is not None


# --- authors ------------------------------------------------------------------


def get_author_or_404(db: Session, author_id: int) -> Author:
    author = db.get(Author, author_id)
    if author is None:
        raise not_found("author", author_id)
    return author


def create_author(db: Session, name: str) -> Author:
    author = Author(name=name, name_key=normalize(name))
    db.add(author)
    db.flush()
    return author


def update_author(author: Author, name: str | None) -> Author:
    if name is not None:
        author.name = name
        author.name_key = normalize(name)
    return author


def delete_author(db: Session, author: Author) -> None:
    if _has_row(db, sa.select(BookAuthor.book_id).where(BookAuthor.author_id == author.id)):
        raise Conflict("The author is used by a book", code="IN_USE", details={"id": author.id})
    db.delete(author)


# --- publishers ---------------------------------------------------------------


def get_publisher_or_404(db: Session, publisher_id: int) -> Publisher:
    publisher = db.get(Publisher, publisher_id)
    if publisher is None:
        raise not_found("publisher", publisher_id)
    return publisher


def _check_unique_publisher(db: Session, name: str, *, own_id: int | None = None) -> None:
    stmt = sa.select(Publisher.id).where(Publisher.name_key == normalize(name))
    if own_id is not None:
        stmt = stmt.where(Publisher.id != own_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A publisher with this name already exists", details={"field": "name"})


def create_publisher(db: Session, name: str) -> Publisher:
    _check_unique_publisher(db, name)
    publisher = Publisher(name=name, name_key=normalize(name))
    db.add(publisher)
    db.flush()
    return publisher


def update_publisher(db: Session, publisher: Publisher, name: str | None) -> Publisher:
    if name is not None:
        _check_unique_publisher(db, name, own_id=publisher.id)
        publisher.name = name
        publisher.name_key = normalize(name)
    return publisher


def delete_publisher(db: Session, publisher: Publisher) -> None:
    if _has_row(db, sa.select(Book.id).where(Book.publisher_id == publisher.id)):
        raise Conflict("The publisher is used by a book", code="IN_USE", details={"id": publisher.id})
    db.delete(publisher)
