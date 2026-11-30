"""Authors and publishers (LIB-CAT-01)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from lms.catalog.lookups import get_or_404, has_rows, is_taken
from lms.catalog.models import Author, Book, BookAuthor, Publisher
from lms.core.errors import Conflict
from lms.core.text import normalize

# --- authors ----------------------------------------------------------------------


def get_author_or_404(db: Session, author_id: int) -> Author:
    return get_or_404(db, Author, "author", author_id)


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
    if has_rows(db, BookAuthor.book_id, BookAuthor.author_id == author.id):
        raise Conflict("The author is used by a book", code="IN_USE", details={"id": author.id})
    db.delete(author)


# --- publishers -------------------------------------------------------------------


def get_publisher_or_404(db: Session, publisher_id: int) -> Publisher:
    return get_or_404(db, Publisher, "publisher", publisher_id)


def _check_unique_publisher(db: Session, name: str, *, own_id: int | None = None) -> None:
    if is_taken(db, Publisher.id, Publisher.name_key, normalize(name), own_id=own_id):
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
    if has_rows(db, Book.id, Book.publisher_id == publisher.id):
        raise Conflict("The publisher is used by a book", code="IN_USE", details={"id": publisher.id})
    db.delete(publisher)
