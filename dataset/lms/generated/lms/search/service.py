"""Business logic of module 9: catalog search (LIB-SRCH-01 to LIB-SRCH-08).

The whole search runs in SQL so that a catalog of 100,000 books stays fast: titles, authors and
publishers have stored normalized keys; subtitles are normalized by the ``lms_normalize`` SQL function.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.catalog.service import book_out
from lms.core.pagination import Page, PageParams
from lms.core.text import normalize
from lms.loans.models import Loan
from lms.search.schemas import SearchItemOut

SortKey = Literal["relevance", "title", "year_desc", "year_asc", "popularity"]

# Status of a copy that is on the shelf and can be lent (LIB-SRCH-04).
_AVAILABLE_STATUS = "available"

# LIB-SRCH-04: copies that do not make a book show up for a branch. This is a search-specific list
# (copies that cannot be found at a branch any more); it is independent of the catalog's own
# ``GONE_STATUSES`` and must not be replaced by it.
_NO_SHELF_STATUSES = ("lost", "withdrawn")

# Every ordering ends with the same tie-breakers.
_TIE_BREAK = [Book.title_key, Book.id]

# Order-by lists per sort key; ``popularity`` is built in ``_sort_order`` because it needs the loan counts.
_ORDER_BY: dict[str, list[Any]] = {
    "title": _TIE_BREAK,
    "year_desc": [Book.publication_year.desc(), *_TIE_BREAK],
    "year_asc": [Book.publication_year, *_TIE_BREAK],
    "relevance": [sa.literal_column("score").desc(), *_TIE_BREAK],
}


@dataclass(frozen=True)
class SearchFilters:
    """The filter criteria of one search (LIB-SRCH-02 to LIB-SRCH-04)."""

    q: str | None = None
    author: str | None = None
    publisher: str | None = None
    language: str | None = None
    year_from: int | None = None
    year_to: int | None = None
    classification_prefix: str | None = None
    branch_id: int | None = None
    available_only: bool = False


def _contains(column: sa.ColumnElement[str | None], needle: str) -> sa.ColumnElement[bool]:
    return sa.func.instr(column, needle) > 0


def _author_contains(needle: str) -> sa.ColumnElement[bool]:
    return sa.exists().where(
        BookAuthor.book_id == Book.id,
        Author.id == BookAuthor.author_id,
        _contains(Author.name_key, needle),
    )


def tokens_of(q: str | None) -> list[str]:
    """LIB-SRCH-02: the normalized white-space separated tokens of ``q``."""
    return [normalize(t) for t in (q or "").split()]


def _token_match(token: str) -> sa.ColumnElement[bool]:
    return sa.or_(
        _contains(Book.title_key, token),
        _contains(sa.func.lms_normalize(Book.subtitle), token),
        _author_contains(token),
        _contains(Publisher.name_key, token),
        _contains(Book.isbn, token),
    )


def _token_score(token: str) -> sa.ColumnElement[int]:
    """LIB-SRCH-05: the highest applicable value for one token."""
    return sa.case(
        (Book.isbn == token, 10),
        (_contains(Book.title_key, token), 3),
        (_author_contains(token), 2),
        (
            sa.or_(_contains(sa.func.lms_normalize(Book.subtitle), token), _contains(Publisher.name_key, token)),
            1,
        ),
        else_=0,
    )


def _loan_counts(book_ids: Sequence[int] | None = None) -> sa.Subquery:
    """Loan count per book; restricted to ``book_ids`` when given."""
    query = (
        sa.select(Copy.book_id.label("book_id"), sa.func.count(Loan.id).label("loan_count"))
        .join(Loan, Loan.copy_id == Copy.id)
        .group_by(Copy.book_id)
    )
    if book_ids is not None:
        query = query.where(Copy.book_id.in_(book_ids))
    return query.subquery()


def _copy_conditions(filters: SearchFilters) -> list[sa.ColumnElement[bool]]:
    """LIB-SRCH-04: availability and branch conditions on the copies of a book."""
    if filters.available_only:
        copy_filter = [Copy.book_id == Book.id, Copy.status == _AVAILABLE_STATUS]
        if filters.branch_id is not None:
            copy_filter.append(Copy.current_branch_id == filters.branch_id)
        return [sa.exists().where(*copy_filter)]
    if filters.branch_id is not None:
        return [
            sa.exists().where(
                Copy.book_id == Book.id,
                Copy.current_branch_id == filters.branch_id,
                Copy.status.not_in(_NO_SHELF_STATUSES),
            )
        ]
    return []


def _filter_conditions(filters: SearchFilters) -> list[sa.ColumnElement[bool]]:
    """All WHERE conditions of a search: q tokens, author, publisher, language, years, classification, copies."""
    conditions: list[sa.ColumnElement[bool]] = [_token_match(t) for t in tokens_of(filters.q)]

    if filters.author:
        conditions.append(_author_contains(normalize(filters.author)))
    if filters.publisher:
        conditions.append(_contains(Publisher.name_key, normalize(filters.publisher)))
    if filters.language:
        conditions.append(Book.language == filters.language)
    if filters.year_from is not None:
        conditions.append(Book.publication_year >= filters.year_from)
    if filters.year_to is not None:
        conditions.append(Book.publication_year <= filters.year_to)
    if filters.classification_prefix:
        conditions.append(Book.classification.startswith(filters.classification_prefix, autoescape=True))

    conditions.extend(_copy_conditions(filters))
    return conditions


def _relevance_score(tokens: Sequence[str]) -> sa.ColumnElement[int]:
    """LIB-SRCH-05: the sum of the token scores; 0 without tokens."""
    if not tokens:
        return sa.literal(0)
    return sum((_token_score(t) for t in tokens[1:]), _token_score(tokens[0]))


def _sort_order(sort: SortKey, counts: sa.Subquery | None) -> list[Any]:
    """The ORDER BY list of ``sort``; ``counts`` (see ``_loan_counts``) is required for ``popularity``."""
    if sort == "popularity":
        assert counts is not None
        return [sa.func.coalesce(counts.c.loan_count, 0).desc(), *_TIE_BREAK]
    return _ORDER_BY.get(sort, _ORDER_BY["relevance"])


def _count_and_page(db: Session, query: sa.Select[Any], order: list[Any], page: PageParams) -> tuple[int, Sequence[Any]]:
    """The total number of rows of ``query`` and the rows of the requested page in ``order``."""
    total = db.scalar(sa.select(sa.func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = db.execute(query.order_by(*order).limit(page.page_size).offset(page.offset)).all()
    return total, rows


def _load_items(db: Session, rows: Sequence[Any]) -> list[SearchItemOut]:
    """Load the books and loan counts of the result ``rows`` and build the response items."""
    book_ids = [r.id for r in rows]
    if not book_ids:
        return []
    counts = _loan_counts(book_ids)
    loan_counts: dict[int, int] = {
        book_id: count for book_id, count in db.execute(sa.select(counts.c.book_id, counts.c.loan_count))
    }
    books = {b.id: b for b in db.scalars(sa.select(Book).where(Book.id.in_(book_ids)))}
    return [
        SearchItemOut(book=book_out(db, books[r.id]), score=int(r.score), loan_count=loan_counts.get(r.id, 0))
        for r in rows
    ]


def search_books(
    db: Session,
    page: PageParams,
    *,
    q: str | None,
    author: str | None,
    publisher: str | None,
    language: str | None,
    year_from: int | None,
    year_to: int | None,
    classification_prefix: str | None,
    branch_id: int | None,
    available_only: bool,
    sort: SortKey,
) -> Page[SearchItemOut]:
    filters = SearchFilters(
        q=q,
        author=author,
        publisher=publisher,
        language=language,
        year_from=year_from,
        year_to=year_to,
        classification_prefix=classification_prefix,
        branch_id=branch_id,
        available_only=available_only,
    )
    score = _relevance_score(tokens_of(filters.q))
    query = sa.select(Book.id.label("id"), Book.title_key.label("title_key"), score.label("score")).join(
        Publisher, Publisher.id == Book.publisher_id
    )
    conditions = _filter_conditions(filters)
    if conditions:
        query = query.where(*conditions)

    counts = None
    if sort == "popularity":
        counts = _loan_counts()
        query = query.outerjoin(counts, counts.c.book_id == Book.id)

    total, rows = _count_and_page(db, query, _sort_order(sort, counts), page)
    return Page[SearchItemOut](items=_load_items(db, rows), page=page.page, page_size=page.page_size, total=total)
