"""Business logic of module 9: catalog search (LIB-SRCH-01 to LIB-SRCH-08).

The whole search runs in SQL so that a catalog of 100,000 books stays fast: titles, authors and
publishers have stored normalized keys; subtitles are normalized by the ``lms_normalize`` SQL function.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.catalog.service import book_out
from lms.catalog.status import GONE_STATUSES, CopyStatus
from lms.core.pagination import Page, PageParams, paginate
from lms.core.text import normalize
from lms.loans.models import Loan
from lms.search.schemas import SearchItemOut

SortKey = Literal["relevance", "title", "year_desc", "year_asc", "popularity"]

# LIB-SRCH-05: the value of one matching token is the highest applicable weight below.
_WEIGHT_ISBN_EXACT = 10
_WEIGHT_TITLE = 3
_WEIGHT_AUTHOR = 2
_WEIGHT_SUBTITLE = 1
_WEIGHT_PUBLISHER = 1

_AVAILABLE: CopyStatus = "available"

_SUBTITLE_KEY = sa.func.lms_normalize(Book.subtitle)

# Columns a token is searched in (substring match), with the weight of a hit; the author is handled
# separately because it is a to-many relation.
_WEIGHTED_COLUMNS: tuple[tuple[sa.ColumnElement[str | None], int], ...] = (
    (Book.title_key, _WEIGHT_TITLE),
    (_SUBTITLE_KEY, _WEIGHT_SUBTITLE),
    (Publisher.name_key, _WEIGHT_PUBLISHER),
)
# The ISBN matches by substring but only scores on an exact match.
_UNWEIGHTED_COLUMNS: tuple[sa.ColumnElement[str | None], ...] = (Book.isbn,)

_TIE_BREAK = (Book.title_key, Book.id)


@dataclass(frozen=True)
class SearchFilters:
    """The filter arguments of one catalog search (all optional / neutral by default)."""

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


def _tokens_of(q: str | None) -> list[str]:
    """LIB-SRCH-02: the normalized white-space separated tokens of ``q``."""
    return [normalize(t) for t in (q or "").split()]


def _token_match(token: str) -> sa.ColumnElement[bool]:
    columns = [column for column, _ in _WEIGHTED_COLUMNS] + list(_UNWEIGHTED_COLUMNS)
    return sa.or_(*(_contains(column, token) for column in columns), _author_contains(token))


def _token_score(token: str) -> sa.ColumnElement[int]:
    """LIB-SRCH-05: the highest applicable value for one token."""
    weighted = [(_contains(column, token), weight) for column, weight in _WEIGHTED_COLUMNS]
    weighted.append((_author_contains(token), _WEIGHT_AUTHOR))
    weighted.sort(key=lambda pair: pair[1], reverse=True)
    return sa.case((Book.isbn == token, _WEIGHT_ISBN_EXACT), *weighted, else_=0)


def _score_expression(tokens: Sequence[str]) -> sa.ColumnElement[int]:
    """LIB-SRCH-05: the sum of the token scores (0 without tokens)."""
    if not tokens:
        return sa.literal(0)
    return sum((_token_score(t) for t in tokens[1:]), _token_score(tokens[0]))


def _copy_filter(available_only: bool, branch_id: int | None) -> sa.ColumnElement[bool] | None:
    """LIB-SRCH-04: the copy based condition, or ``None`` when neither option is set."""
    if not available_only and branch_id is None:
        return None
    criteria: list[sa.ColumnElement[bool]] = [Copy.book_id == Book.id]
    if available_only:
        criteria.append(Copy.status == _AVAILABLE)
    else:
        criteria.append(Copy.status.not_in(GONE_STATUSES))
    if branch_id is not None:
        criteria.append(Copy.current_branch_id == branch_id)
    return sa.exists().where(*criteria)


def _build_conditions(filters: SearchFilters, tokens: Sequence[str]) -> list[sa.ColumnElement[bool]]:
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
    copy_filter = _copy_filter(filters.available_only, filters.branch_id)
    if copy_filter is not None:
        conditions.append(copy_filter)
    return conditions


def _loan_counts_query(book_ids: Sequence[int] | None = None) -> sa.Select[tuple[int, int]]:
    """Loans per book (``book_id``, ``loan_count``), optionally restricted to ``book_ids``."""
    stmt = (
        sa.select(Copy.book_id.label("book_id"), sa.func.count(Loan.id).label("loan_count"))
        .join(Loan, Loan.copy_id == Copy.id)
        .group_by(Copy.book_id)
    )
    if book_ids is not None:
        stmt = stmt.where(Copy.book_id.in_(book_ids))
    return stmt


_OrderBuilder = Callable[[sa.Subquery], list[sa.ColumnElement[object]]]

_ORDERINGS: dict[str, _OrderBuilder] = {
    "relevance": lambda counts: [sa.literal_column("score").desc(), *_TIE_BREAK],
    "title": lambda counts: [*_TIE_BREAK],
    "year_desc": lambda counts: [Book.publication_year.desc(), *_TIE_BREAK],
    "year_asc": lambda counts: [Book.publication_year, *_TIE_BREAK],
    "popularity": lambda counts: [sa.func.coalesce(counts.c.loan_count, 0).desc(), *_TIE_BREAK],
}
# Sort keys whose ordering reads the loan counts and therefore needs them joined.
_SORTS_JOINING_LOAN_COUNTS = frozenset({"popularity"})


def _order_clauses(sort: SortKey, counts: sa.Subquery) -> list[sa.ColumnElement[object]]:
    return _ORDERINGS[sort](counts)


def _books_by_id(db: Session, ids: Sequence[int]) -> list[Book]:
    """The books with the given ids, in the order of ``ids``."""
    by_id = {b.id: b for b in db.scalars(sa.select(Book).where(Book.id.in_(ids)))}
    return [by_id[i] for i in ids]


def _load_page_items(db: Session, ids: Sequence[int], score: sa.ColumnElement[int]) -> list[SearchItemOut]:
    if not ids:
        return []
    counts = _loan_counts_query(ids).subquery()
    stats = {
        row.id: row
        for row in db.execute(
            sa.select(Book.id.label("id"), score.label("score"), sa.func.coalesce(counts.c.loan_count, 0).label("loans"))
            .join(Publisher, Publisher.id == Book.publisher_id)
            .outerjoin(counts, counts.c.book_id == Book.id)
            .where(Book.id.in_(ids))
        )
    }
    return [
        SearchItemOut(book=book_out(db, book), score=int(stats[book.id].score), loan_count=int(stats[book.id].loans))
        for book in _books_by_id(db, ids)
    ]


def _search(db: Session, page: PageParams, filters: SearchFilters, sort: SortKey) -> Page[SearchItemOut]:
    tokens = _tokens_of(filters.q)
    score = _score_expression(tokens)

    stmt = sa.select(Book.id, score.label("score")).join(Publisher, Publisher.id == Book.publisher_id)
    conditions = _build_conditions(filters, tokens)
    if conditions:
        stmt = stmt.where(*conditions)

    counts = _loan_counts_query().subquery()
    if sort in _SORTS_JOINING_LOAN_COUNTS:
        stmt = stmt.outerjoin(counts, counts.c.book_id == Book.id)
    stmt = stmt.order_by(*_order_clauses(sort, counts))

    id_page = paginate(db, stmt, page)
    items = _load_page_items(db, id_page.items, score)
    return Page[SearchItemOut](items=items, page=page.page, page_size=page.page_size, total=id_page.total)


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
    return _search(db, page, filters, sort)
