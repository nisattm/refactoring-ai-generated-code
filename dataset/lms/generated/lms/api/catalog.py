"""Catalog endpoints (section 8.3)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request, Response
from sqlalchemy.orm import Session

from lms.api.common import PositiveId, apply_filters, changed_fields, no_content, now_of, search_needle, settings_of
from lms.auth.deps import AnyUser, StaffOnly
from lms.auth.models import User
from lms.catalog import service
from lms.catalog.isbn import normalize_isbn
from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.catalog.schemas import (
    AuthorOut,
    BookCreateIn,
    BookOut,
    BookPatchIn,
    CopyCreateIn,
    CopyOut,
    CopyPatchIn,
    NameIn,
    NamePatchIn,
    PublisherOut,
    WithdrawIn,
    copy_out,
)
from lms.catalog.status import CopyStatus
from lms.core.db import SessionDep
from lms.core.errors import ValidationFailed
from lms.core.pagination import Page, PageDep, PageParams, paginate
from lms.preservation.schemas import Condition

router = APIRouter(tags=["catalog"])


def _author_out(author: Author) -> AuthorOut:
    return AuthorOut(id=author.id, name=author.name)


def _publisher_out(publisher: Publisher) -> PublisherOut:
    return PublisherOut(id=publisher.id, name=publisher.name)


def _name_list(
    db: Session,
    model: type[Author] | type[Publisher],
    out: Callable[[Any], Any],
    q: str | None,
    page: PageParams,
) -> Page[Any]:
    """Authors or publishers ordered by name; ``q`` is a case-insensitive part of the name."""
    stmt = sa.select(model).order_by(model.name_key, model.id)
    needle = search_needle(q)
    if needle:
        stmt = stmt.where(model.name_key.contains(needle, autoescape=True))
    return paginate(db, stmt, page, out)


def _book_list_stmt(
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
    stmt = apply_filters(stmt, (Book.publisher_id, publisher_id))
    if language is not None:
        stmt = stmt.where(Book.language == language.strip())
    if classification_prefix is not None and classification_prefix.strip():
        stmt = stmt.where(Book.classification.startswith(classification_prefix.strip(), autoescape=True))
    return stmt


def _check_publication_year(fields: dict[str, Any], today: datetime.date) -> None:
    """The publication year, when the request contains one, must not be in the future."""
    if "publication_year" in fields:
        service.check_publication_year(fields["publication_year"], today)


def _copy_list_stmt(
    book_id: int, status: str | None, branch_id: int | None, condition: str | None, donated: bool | None
) -> sa.Select[tuple[Copy]]:
    stmt = sa.select(Copy).where(Copy.book_id == book_id).order_by(Copy.id)
    stmt = apply_filters(stmt, (Copy.status, status), (Copy.current_branch_id, branch_id), (Copy.condition, condition))
    if donated is not None:
        stmt = stmt.where(Copy.donation_id.is_not(None) if donated else Copy.donation_id.is_(None))
    return stmt


def _new_copy(request: Request, db: Session, user: User, book_id: int, body: CopyCreateIn) -> Copy:
    """The checks of a new copy in order (acquisition date, book), then ``service.add_copy``."""
    now = now_of(request)
    acquired_on = body.acquired_on if body.acquired_on is not None else now.date()
    service.check_acquired_on(acquired_on, now.date())
    book = service.get_book_or_404(db, book_id)
    return service.add_copy(
        db,
        now,
        user,
        book,
        barcode=body.barcode,
        home_branch_id=body.home_branch_id,
        price=body.price,
        acquired_on=acquired_on,
        shelf_location=body.shelf_location,
        holidays=settings_of(request).holidays,
    )


# --- authors ----------------------------------------------------------------------


@router.post("/authors", response_model=AuthorOut, status_code=201)
def create_author(body: NameIn, db: SessionDep, _: StaffOnly) -> AuthorOut:
    return _author_out(service.create_author(db, body.name))


@router.get("/authors", response_model=Page[AuthorOut])
def list_authors(db: SessionDep, _: AnyUser, page: PageDep, q: Annotated[str | None, Query()] = None) -> Page[AuthorOut]:
    return _name_list(db, Author, _author_out, q, page)


@router.get("/authors/{author_id}", response_model=AuthorOut)
def get_author(author_id: PositiveId, db: SessionDep, _: AnyUser) -> AuthorOut:
    return _author_out(service.get_author_or_404(db, author_id))


@router.patch("/authors/{author_id}", response_model=AuthorOut)
def update_author(author_id: PositiveId, body: NamePatchIn, db: SessionDep, _: StaffOnly) -> AuthorOut:
    return _author_out(service.update_author(service.get_author_or_404(db, author_id), body.name))


@router.delete("/authors/{author_id}", status_code=204)
def delete_author(author_id: PositiveId, db: SessionDep, _: StaffOnly) -> Response:
    service.delete_author(db, service.get_author_or_404(db, author_id))
    return no_content()


# --- publishers -------------------------------------------------------------------


@router.post("/publishers", response_model=PublisherOut, status_code=201)
def create_publisher(body: NameIn, db: SessionDep, _: StaffOnly) -> PublisherOut:
    return _publisher_out(service.create_publisher(db, body.name))


@router.get("/publishers", response_model=Page[PublisherOut])
def list_publishers(
    db: SessionDep, _: AnyUser, page: PageDep, q: Annotated[str | None, Query()] = None
) -> Page[PublisherOut]:
    return _name_list(db, Publisher, _publisher_out, q, page)


@router.get("/publishers/{publisher_id}", response_model=PublisherOut)
def get_publisher(publisher_id: PositiveId, db: SessionDep, _: AnyUser) -> PublisherOut:
    return _publisher_out(service.get_publisher_or_404(db, publisher_id))


@router.patch("/publishers/{publisher_id}", response_model=PublisherOut)
def update_publisher(publisher_id: PositiveId, body: NamePatchIn, db: SessionDep, _: StaffOnly) -> PublisherOut:
    return _publisher_out(service.update_publisher(db, service.get_publisher_or_404(db, publisher_id), body.name))


@router.delete("/publishers/{publisher_id}", status_code=204)
def delete_publisher(publisher_id: PositiveId, db: SessionDep, _: StaffOnly) -> Response:
    service.delete_publisher(db, service.get_publisher_or_404(db, publisher_id))
    return no_content()


# --- books ------------------------------------------------------------------------


@router.post("/books", response_model=BookOut, status_code=201)
def create_book(body: BookCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> BookOut:
    now = now_of(request)
    fields = body.model_dump()
    _check_publication_year(fields, now.date())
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
    stmt = _book_list_stmt(isbn, author_id, publisher_id, language, classification_prefix)
    return paginate(db, stmt, page, lambda b: service.book_out(db, b))


@router.get("/books/{book_id}", response_model=BookOut)
def get_book(book_id: PositiveId, db: SessionDep, _: AnyUser) -> BookOut:
    return service.book_out(db, service.get_book_or_404(db, book_id))


@router.patch("/books/{book_id}", response_model=BookOut)
def update_book(
    book_id: PositiveId, body: BookPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> BookOut:
    now = now_of(request)
    fields = changed_fields(body)
    _check_publication_year(fields, now.date())
    book = service.get_book_or_404(db, book_id)
    return service.book_out(db, service.update_book(db, now, staff.user, book, fields))


@router.delete("/books/{book_id}", status_code=204)
def delete_book(book_id: PositiveId, request: Request, db: SessionDep, staff: StaffOnly) -> Response:
    service.delete_book(db, now_of(request), staff.user, service.get_book_or_404(db, book_id))
    return no_content()


# --- copies -----------------------------------------------------------------------


@router.post("/books/{book_id}/copies", response_model=CopyOut, status_code=201)
def add_copy(
    book_id: PositiveId, body: CopyCreateIn, request: Request, db: SessionDep, staff: StaffOnly
) -> CopyOut:
    return copy_out(_new_copy(request, db, staff.user, book_id, body))


@router.get("/books/{book_id}/copies", response_model=Page[CopyOut])
def list_copies(
    book_id: PositiveId,
    db: SessionDep,
    _: AnyUser,
    page: PageDep,
    status: Annotated[CopyStatus | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    donated: Annotated[bool | None, Query()] = None,
    condition: Annotated[Condition | None, Query()] = None,
) -> Page[CopyOut]:
    book = service.get_book_or_404(db, book_id)
    return paginate(db, _copy_list_stmt(book.id, status, branch_id, condition, donated), page, copy_out)


@router.get("/copies/by-barcode/{barcode}", response_model=CopyOut)
def get_copy_by_barcode(barcode: str, db: SessionDep, _: AnyUser) -> CopyOut:
    return copy_out(service.get_copy_by_barcode_or_404(db, barcode.strip()))


@router.get("/copies/{copy_id}", response_model=CopyOut)
def get_copy(copy_id: PositiveId, db: SessionDep, _: AnyUser) -> CopyOut:
    return copy_out(service.get_copy_or_404(db, copy_id))


@router.patch("/copies/{copy_id}", response_model=CopyOut)
def update_copy(
    copy_id: PositiveId, body: CopyPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> CopyOut:
    fields = changed_fields(body)
    copy = service.get_copy_or_404(db, copy_id)
    return copy_out(service.update_copy(db, now_of(request), staff.user, copy, fields))


@router.post("/copies/{copy_id}/withdraw", response_model=CopyOut)
def withdraw_copy(
    copy_id: PositiveId, body: WithdrawIn, request: Request, db: SessionDep, staff: StaffOnly
) -> CopyOut:
    copy = service.get_copy_or_404(db, copy_id)
    return copy_out(service.withdraw_copy(db, now_of(request), staff.user, copy, body.reason))


@router.post("/copies/{copy_id}/repair", response_model=CopyOut)
def repair_copy(copy_id: PositiveId, request: Request, db: SessionDep, staff: StaffOnly) -> CopyOut:
    copy = service.get_copy_or_404(db, copy_id)
    return copy_out(service.repair_copy(db, now_of(request), staff.user, copy, settings_of(request).holidays))
