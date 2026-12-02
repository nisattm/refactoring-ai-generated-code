"""Author and publisher endpoints (section 8.3)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, TypeVar

import sqlalchemy as sa
from fastapi import APIRouter, Query, Response
from sqlalchemy.orm import Session

from lms.api.common import AuthorId, PublisherId, search_needle
from lms.auth.deps import AnyUser, StaffOnly
from lms.catalog import service
from lms.catalog.models import Author, Publisher
from lms.catalog.schemas import AuthorOut, NameIn, NamePatchIn, PublisherOut
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate

router = APIRouter(tags=["catalog"])

_Named = TypeVar("_Named", Author, Publisher)
_NamedOut = TypeVar("_NamedOut", AuthorOut, PublisherOut)


def _author_out(author: Author) -> AuthorOut:
    return AuthorOut(id=author.id, name=author.name)


def _publisher_out(publisher: Publisher) -> PublisherOut:
    return PublisherOut(id=publisher.id, name=publisher.name)


def _name_search(stmt: sa.Select, model: type[Author] | type[Publisher], q: str | None) -> sa.Select:
    needle = search_needle(q)
    if needle:
        stmt = stmt.where(model.name_key.contains(needle, autoescape=True))
    return stmt


def _name_page(
    db: Session,
    page: PageDep,
    model: type[_Named],
    to_out: Callable[[_Named], _NamedOut],
    q: str | None,
) -> Page[_NamedOut]:
    """One page of authors or publishers, ordered by name and narrowed by the name search ``q``."""
    stmt = _name_search(sa.select(model).order_by(model.name_key, model.id), model, q)
    return paginate(db, stmt, page, to_out)


# --- authors ----------------------------------------------------------------------


@router.post("/authors", response_model=AuthorOut, status_code=201)
def create_author(body: NameIn, db: SessionDep, _: StaffOnly) -> AuthorOut:
    return _author_out(service.create_author(db, body.name))


@router.get("/authors", response_model=Page[AuthorOut])
def list_authors(
    db: SessionDep, _: AnyUser, page: PageDep, q: Annotated[str | None, Query()] = None
) -> Page[AuthorOut]:
    return _name_page(db, page, Author, _author_out, q)


@router.get("/authors/{author_id}", response_model=AuthorOut)
def get_author(author_id: AuthorId, db: SessionDep, _: AnyUser) -> AuthorOut:
    return _author_out(service.get_author_or_404(db, author_id))


@router.patch("/authors/{author_id}", response_model=AuthorOut)
def update_author(author_id: AuthorId, body: NamePatchIn, db: SessionDep, _: StaffOnly) -> AuthorOut:
    return _author_out(service.update_author(service.get_author_or_404(db, author_id), body.name))


@router.delete("/authors/{author_id}", status_code=204)
def delete_author(author_id: AuthorId, db: SessionDep, _: StaffOnly) -> Response:
    service.delete_author(db, service.get_author_or_404(db, author_id))
    return Response(status_code=204)


# --- publishers -------------------------------------------------------------------


@router.post("/publishers", response_model=PublisherOut, status_code=201)
def create_publisher(body: NameIn, db: SessionDep, _: StaffOnly) -> PublisherOut:
    return _publisher_out(service.create_publisher(db, body.name))


@router.get("/publishers", response_model=Page[PublisherOut])
def list_publishers(
    db: SessionDep, _: AnyUser, page: PageDep, q: Annotated[str | None, Query()] = None
) -> Page[PublisherOut]:
    return _name_page(db, page, Publisher, _publisher_out, q)


@router.get("/publishers/{publisher_id}", response_model=PublisherOut)
def get_publisher(publisher_id: PublisherId, db: SessionDep, _: AnyUser) -> PublisherOut:
    return _publisher_out(service.get_publisher_or_404(db, publisher_id))


@router.patch("/publishers/{publisher_id}", response_model=PublisherOut)
def update_publisher(publisher_id: PublisherId, body: NamePatchIn, db: SessionDep, _: StaffOnly) -> PublisherOut:
    publisher = service.update_publisher(db, service.get_publisher_or_404(db, publisher_id), body.name)
    return _publisher_out(publisher)


@router.delete("/publishers/{publisher_id}", status_code=204)
def delete_publisher(publisher_id: PublisherId, db: SessionDep, _: StaffOnly) -> Response:
    service.delete_publisher(db, service.get_publisher_or_404(db, publisher_id))
    return Response(status_code=204)
