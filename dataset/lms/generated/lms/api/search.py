"""Search endpoint (section 15.1)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from lms.auth.deps import AnyUser
from lms.core.db import SessionDep
from lms.core.errors import ValidationFailed
from lms.core.pagination import Page, PageDep
from lms.search import service
from lms.search.schemas import SearchItemOut

router = APIRouter(prefix="/search", tags=["search"])

MAX_Q_LENGTH = 200


def _clean(value: str | None) -> str | None:
    """The value without surrounding whitespace; an absent value stays absent."""
    return value.strip() if value is not None else None


def _validate(q: str | None, year_from: int | None, year_to: int | None) -> None:
    """``q`` (already cleaned) must be short enough and the year range must not be reversed."""
    if q is not None and len(q) > MAX_Q_LENGTH:
        raise ValidationFailed.single("q", f"q must be at most {MAX_Q_LENGTH} characters")
    if year_from is not None and year_to is not None and year_from > year_to:
        raise ValidationFailed.single("year_from", "year_from must not be greater than year_to")


@router.get("/books", response_model=Page[SearchItemOut])
def search_books(
    db: SessionDep,
    _: AnyUser,
    page: PageDep,
    q: Annotated[str | None, Query()] = None,
    author: Annotated[str | None, Query()] = None,
    publisher: Annotated[str | None, Query()] = None,
    language: Annotated[str | None, Query()] = None,
    year_from: Annotated[int | None, Query()] = None,
    year_to: Annotated[int | None, Query()] = None,
    classification_prefix: Annotated[str | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    available_only: Annotated[bool, Query()] = False,
    sort: Annotated[service.SortKey, Query()] = "relevance",
) -> Page[SearchItemOut]:
    q = _clean(q)
    _validate(q, year_from, year_to)
    return service.search_books(
        db,
        page,
        q=q,
        author=_clean(author),
        publisher=_clean(publisher),
        language=_clean(language),
        year_from=year_from,
        year_to=year_to,
        classification_prefix=_clean(classification_prefix),
        branch_id=branch_id,
        available_only=available_only,
        sort=sort,
    )
