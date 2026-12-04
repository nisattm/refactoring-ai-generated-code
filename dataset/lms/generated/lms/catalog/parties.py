"""Authors and publishers (LIB-CAT-01)."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog._common import exists, get_or_404, in_use, require_unique
from lms.catalog.models import Author, Book, BookAuthor, Publisher
from lms.core.text import normalize


def get_author_or_404(db: Session, author_id: int) -> Author:
    return get_or_404(db, Author, "author", author_id)


def get_publisher_or_404(db: Session, publisher_id: int) -> Publisher:
    return get_or_404(db, Publisher, "publisher", publisher_id)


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
    if exists(db, sa.select(BookAuthor.book_id).where(BookAuthor.author_id == author.id)):
        raise in_use("The author is used by a book", author.id)
    db.delete(author)


def _check_unique_publisher(db: Session, name: str, *, own_id: int | None = None) -> None:
    require_unique(
        db,
        Publisher.id,
        Publisher.name_key,
        normalize(name),
        message="A publisher with this name already exists",
        field="name",
        own_id=own_id,
    )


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
    if exists(db, sa.select(Book.id).where(Book.publisher_id == publisher.id)):
        raise in_use("The publisher is used by a book", publisher.id)
    db.delete(publisher)
