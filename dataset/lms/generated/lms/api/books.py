"""Book endpoints (section 8.3)."""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request, Response

from lms.api.common import PathId, body_fields, now_of, patch_fields
from lms.auth.deps import AnyUser, StaffOnly
from lms.catalog import service
from lms.catalog.isbn import normalize_isbn
from lms.catalog.models import Book, BookAuthor
from lms.catalog.schemas import BookCreateIn, BookOut, BookPatchIn
from lms.core.db import SessionDep
from lms.core.errors import ValidationFailed
from lms.core.pagination import Page, PageDep, paginate

router = APIRouter(tags=["catalog"])


def _check_year_if_sent(fields: Mapping[str, Any], today: datetime.date) -> None:
    """Validate ``publication_year`` when ``fields`` contains it.

    Both endpoints run this before loading the book, so an invalid year is reported first.
    """
    if "publication_year" in fields:
        service.check_publication_year(fields["publication_year"], today)


def _book_list_stmt(
    *,
    isbn: str | None,
    author_id: int | None,
    publisher_id: int | None,
    language: str | None,
    classification_prefix: str | None,
) -> sa.Select[tuple[Book]]:
    stmt = sa.select(Book).order_by(Book.title_key, Book.id)
    if isbn is not None:
        try:
            stmt = stmt.where(Book.isbn == normalize_isbn(isbn.strip()))
        except ValueError as exc:
            raise ValidationFailed.single("isbn", str(exc)) from None
    if author_id is not None:
        stmt = stmt.where(Book.id.in_(sa.select(BookAuthor.book_id).where(BookAuthor.author_id == author_id)))
    if publisher_id is not None:
        stmt = stmt.where(Book.publisher_id == publisher_id)
    if language is not None:
        stmt = stmt.where(Book.language == language.strip())
    if classification_prefix is not None and classification_prefix.strip():
        stmt = stmt.where(Book.classification.startswith(classification_prefix.strip(), autoescape=True))
    return stmt


@router.post("/books", response_model=BookOut, status_code=201)
def create_book(body: BookCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> BookOut:
    now = now_of(request)
    fields = body_fields(body)
    _check_year_if_sent(fields, now.date())
    book = service.create_book(db, now, staff.user, **fields)
    return service.book_out(db, book)


@router.get("/books", response_model=Page[BookOut])
def list_books(
    db: SessionDep,
    _: AnyUser,
    page: PageDep,
    isbn: Annotated[str | None, Query()] = None,
    author_id: Annotated[int | None, Query()] = None,
    publisher_id: Annotated[int | None, Query()] = None,
    language: Annotated[str | None, Query()] = None,
    classification_prefix: Annotated[str | None, Query()] = None,
) -> Page[BookOut]:
    stmt = _book_list_stmt(
        isbn=isbn,
        author_id=author_id,
        publisher_id=publisher_id,
        language=language,
        classification_prefix=classification_prefix,
    )
    return paginate(db, stmt, page, lambda b: service.book_out(db, b))


@router.get("/books/{book_id}", response_model=BookOut)
def get_book(book_id: PathId, db: SessionDep, _: AnyUser) -> BookOut:
    return service.book_out(db, service.get_book_or_404(db, book_id))


@router.patch("/books/{book_id}", response_model=BookOut)
def update_book(
    book_id: PathId, body: BookPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> BookOut:
    now = now_of(request)
    fields = patch_fields(body)
    _check_year_if_sent(fields, now.date())
    book = service.get_book_or_404(db, book_id)
    return service.book_out(db, service.update_book(db, now, staff.user, book, fields))


@router.delete("/books/{book_id}", status_code=204)
def delete_book(book_id: PathId, request: Request, db: SessionDep, staff: StaffOnly) -> Response:
    service.delete_book(db, now_of(request), staff.user, service.get_book_or_404(db, book_id))
    return Response(status_code=204)
