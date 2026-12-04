"""Business logic of module 9: catalog search (LIB-SRCH-01 to LIB-SRCH-08).

The whole search runs in SQL so that a catalog of 100,000 books stays fast: titles, authors and
publishers have stored normalized keys; subtitles are normalized by the ``lms_normalize`` SQL function.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.catalog.service import book_out
from lms.catalog.status import GONE_STATUSES
from lms.core.pagination import Page, PageParams, paginate
from lms.core.text import normalize
from lms.loans.models import Loan
from lms.search.schemas import SearchItemOut, SortKey

__all__ = ["SearchFilters", "SortKey", "search_books", "tokens_of"]

# The catalog module has no constant for this status.
AVAILABLE_STATUS = "available"

# LIB-SRCH-04: copies that do not make a book show up for a branch. This is the catalog's
# ``GONE_STATUSES`` without "missing": a missing copy still counts for the branch filter.
_NO_SHELF_STATUSES = tuple(s for s in GONE_STATUSES if s != "missing")

# LIB-SRCH-05: the value of the best matching field of a token.
SCORE_ISBN_EXACT = 10
SCORE_TITLE = 3
SCORE_AUTHOR = 2
SCORE_SUBTITLE_OR_PUBLISHER = 1
SCORE_NO_MATCH = 0


@dataclass(frozen=True)
class SearchFilters:
    """All filters and the sort key of one catalog search."""

    q: str | None = None
    author: str | None = None
    publisher: str | None = None
    language: str | None = None
    year_from: int | None = None
    year_to: int | None = None
    classification_prefix: str | None = None
    branch_id: int | None = None
    available_only: bool = False
    sort: SortKey = "relevance"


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
        (Book.isbn == token, SCORE_ISBN_EXACT),
        (_contains(Book.title_key, token), SCORE_TITLE),
        (_author_contains(token), SCORE_AUTHOR),
        (
            sa.or_(_contains(sa.func.lms_normalize(Book.subtitle), token), _contains(Publisher.name_key, token)),
            SCORE_SUBTITLE_OR_PUBLISHER,
        ),
        else_=SCORE_NO_MATCH,
    )


def _shelf_condition(available_only: bool, branch_id: int | None) -> sa.ColumnElement[bool] | None:
    """LIB-SRCH-04: a copy that is available (and at the branch), or at the branch and not gone."""
    if available_only:
        copy_filter = [Copy.book_id == Book.id, Copy.status == AVAILABLE_STATUS]
        if branch_id is not None:
            copy_filter.append(Copy.current_branch_id == branch_id)
        return sa.exists().where(*copy_filter)
    if branch_id is not None:
        return sa.exists().where(
            Copy.book_id == Book.id, Copy.current_branch_id == branch_id, Copy.status.not_in(_NO_SHELF_STATUSES)
        )
    return None


def _filter_conditions(filters: SearchFilters, tokens: Sequence[str]) -> list[sa.ColumnElement[bool]]:
    """All WHERE conditions of the search (LIB-SRCH-01 to LIB-SRCH-04)."""
    conditions: list[sa.ColumnElement[bool]] = [_token_match(t) for t in tokens]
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
    shelf = _shelf_condition(filters.available_only, filters.branch_id)
    if shelf is not None:
        conditions.append(shelf)
    return conditions


def _score_expression(tokens: Sequence[str]) -> sa.ColumnElement[int]:
    """LIB-SRCH-05: the sum of the token scores; 0 without tokens."""
    if not tokens:
        return sa.literal(0)
    return sum((_token_score(t) for t in tokens[1:]), _token_score(tokens[0]))


def _loan_count_select() -> sa.Select[Any]:
    """``(book_id, loan_count)`` of every book that was ever lent; callers may add a ``where``."""
    return (
        sa.select(Copy.book_id.label("book_id"), sa.func.count(Loan.id).label("loan_count"))
        .join(Loan, Loan.copy_id == Copy.id)
        .group_by(Copy.book_id)
    )


_TIE_BREAKERS = (Book.title_key, Book.id)

# An order builder gets the base statement and the score; it returns the (maybe joined) statement and the order.
_OrderBuilder = Callable[[sa.Select[Any], sa.ColumnElement[int]], tuple[sa.Select[Any], list[Any]]]


def _order_popularity(base: sa.Select[Any], score: sa.ColumnElement[int]) -> tuple[sa.Select[Any], list[Any]]:
    counts = _loan_count_select().subquery()
    base = base.outerjoin(counts, counts.c.book_id == Book.id)
    return base, [sa.func.coalesce(counts.c.loan_count, 0).desc(), *_TIE_BREAKERS]


_ORDER_BUILDERS: dict[str, _OrderBuilder] = {
    "popularity": _order_popularity,
    "title": lambda base, score: (base, [*_TIE_BREAKERS]),
    "year_desc": lambda base, score: (base, [Book.publication_year.desc(), *_TIE_BREAKERS]),
    "year_asc": lambda base, score: (base, [Book.publication_year, *_TIE_BREAKERS]),
    "relevance": lambda base, score: (base, [score.desc(), *_TIE_BREAKERS]),
}


def _order_for(sort: SortKey, base: sa.Select[Any], score: sa.ColumnElement[int]) -> sa.Select[Any]:
    """``base`` joined as needed and ordered for ``sort`` (LIB-SRCH-06)."""
    base, order = _ORDER_BUILDERS[sort](base, score)
    return base.order_by(*order)


def _load_page_items(db: Session, book_ids: list[int], score: sa.ColumnElement[int]) -> list[SearchItemOut]:
    """The response items of one page of book ids, in the order of ``book_ids`` (LIB-SRCH-07)."""
    if not book_ids:
        return []
    scores = {
        row.id: int(row.score)
        for row in db.execute(
            sa.select(Book.id.label("id"), score.label("score"))
            .join(Publisher, Publisher.id == Book.publisher_id)
            .where(Book.id.in_(book_ids))
        )
    }
    loan_counts = {
        row.book_id: row.loan_count
        for row in db.execute(_loan_count_select().where(Copy.book_id.in_(book_ids)))
    }
    books = {b.id: b for b in db.scalars(sa.select(Book).where(Book.id.in_(book_ids)))}
    return [
        SearchItemOut(book=book_out(db, books[i]), score=scores[i], loan_count=loan_counts.get(i, 0))
        for i in book_ids
    ]


def run_search(db: Session, page: PageParams, filters: SearchFilters) -> Page[SearchItemOut]:
    tokens = tokens_of(filters.q)
    conditions = _filter_conditions(filters, tokens)
    score = _score_expression(tokens)

    base = sa.select(Book.id).join(Publisher, Publisher.id == Book.publisher_id)
    if conditions:
        base = base.where(*conditions)
    ordered = _order_for(filters.sort, base, score)

    ids = paginate(db, ordered, page)
    items = _load_page_items(db, list(ids.items), score)
    return Page[SearchItemOut](items=items, page=ids.page, page_size=ids.page_size, total=ids.total)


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
    """Search the catalog (keyword form of :func:`run_search`, used by the API layer)."""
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
        sort=sort,
    )
    return run_search(db, page, filters)
