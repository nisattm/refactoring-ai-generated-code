"""Business logic of module 9: catalog search (LIB-SRCH-01 to LIB-SRCH-08).

The whole search runs in SQL so that a catalog of 100,000 books stays fast: titles, authors and
publishers have stored normalized keys; subtitles are normalized by the ``lms_normalize`` SQL function.
"""

from __future__ import annotations

from typing import Literal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.catalog.service import book_out
from lms.catalog.status import GONE_STATUSES
from lms.core.pagination import Page, PageParams
from lms.core.text import normalize
from lms.loans.models import Loan
from lms.search.schemas import SearchItemOut

SortKey = Literal["relevance", "title", "year_desc", "year_asc", "popularity"]

# Score values of LIB-SRCH-05.
SCORE_ISBN_EXACT = 10
SCORE_TITLE = 3
SCORE_AUTHOR = 2
SCORE_SUBTITLE_OR_PUBLISHER = 1


# --- Match primitives ---------------------------------------------------------------------------


def tokens_of(q: str | None) -> list[str]:
    """LIB-SRCH-02: the normalized white-space separated tokens of ``q``."""
    return [normalize(t) for t in (q or "").split()]


def _contains(column: sa.ColumnElement[str | None], needle: str) -> sa.ColumnElement[bool]:
    return sa.func.instr(column, needle) > 0


def _title_contains(token: str) -> sa.ColumnElement[bool]:
    return _contains(Book.title_key, token)


def _subtitle_contains(token: str) -> sa.ColumnElement[bool]:
    return _contains(sa.func.lms_normalize(Book.subtitle), token)


def _publisher_contains(token: str) -> sa.ColumnElement[bool]:
    return _contains(Publisher.name_key, token)


def _author_contains(needle: str) -> sa.ColumnElement[bool]:
    return sa.exists().where(
        BookAuthor.book_id == Book.id,
        Author.id == BookAuthor.author_id,
        _contains(Author.name_key, needle),
    )


# --- Query-text matching and scoring -------------------------------------------------------------


def _token_match(token: str) -> sa.ColumnElement[bool]:
    return sa.or_(
        _title_contains(token),
        _subtitle_contains(token),
        _author_contains(token),
        _publisher_contains(token),
        _contains(Book.isbn, token),
    )


def _token_score(token: str) -> sa.ColumnElement[int]:
    """LIB-SRCH-05: the highest applicable value for one token."""
    return sa.case(
        (Book.isbn == token, SCORE_ISBN_EXACT),
        (_title_contains(token), SCORE_TITLE),
        (_author_contains(token), SCORE_AUTHOR),
        (sa.or_(_subtitle_contains(token), _publisher_contains(token)), SCORE_SUBTITLE_OR_PUBLISHER),
        else_=0,
    )


def _total_score(tokens: list[str]) -> sa.ColumnElement[int]:
    if not tokens:
        return sa.literal(0)
    return sum((_token_score(t) for t in tokens[1:]), _token_score(tokens[0]))


# --- Filters -------------------------------------------------------------------------------------


def _availability_condition(available_only: bool, branch_id: int | None) -> sa.ColumnElement[bool] | None:
    """LIB-SRCH-04: copy based filters."""
    if available_only:
        copy_filter = [Copy.book_id == Book.id, Copy.status == "available"]
        if branch_id is not None:
            copy_filter.append(Copy.current_branch_id == branch_id)
        return sa.exists().where(*copy_filter)
    if branch_id is not None:
        return sa.exists().where(
            Copy.book_id == Book.id, Copy.current_branch_id == branch_id, Copy.status.not_in(GONE_STATUSES)
        )
    return None


def _filter_conditions(
    tokens: list[str],
    *,
    author: str | None,
    publisher: str | None,
    language: str | None,
    year_from: int | None,
    year_to: int | None,
    classification_prefix: str | None,
    branch_id: int | None,
    available_only: bool,
) -> list[sa.ColumnElement[bool]]:
    conditions: list[sa.ColumnElement[bool]] = [_token_match(t) for t in tokens]

    if author:
        conditions.append(_author_contains(normalize(author)))
    if publisher:
        conditions.append(_publisher_contains(normalize(publisher)))
    if language:
        conditions.append(Book.language == language)
    if year_from is not None:
        conditions.append(Book.publication_year >= year_from)
    if year_to is not None:
        conditions.append(Book.publication_year <= year_to)
    if classification_prefix:
        conditions.append(Book.classification.startswith(classification_prefix, autoescape=True))

    availability = _availability_condition(available_only, branch_id)
    if availability is not None:
        conditions.append(availability)
    return conditions


# --- Loan counts and ordering --------------------------------------------------------------------


def _loan_count_query(*book_ids: int) -> sa.Select:
    """Loans per book, optionally restricted to ``book_ids``."""
    query = (
        sa.select(Copy.book_id.label("book_id"), sa.func.count(Loan.id).label("loan_count"))
        .join(Loan, Loan.copy_id == Copy.id)
        .group_by(Copy.book_id)
    )
    if book_ids:
        query = query.where(Copy.book_id.in_(book_ids))
    return query


def _order_by(sort: SortKey, loan_counts: sa.Subquery | None) -> list[sa.ColumnElement]:
    """Ordering for ``sort``; ``title_key`` and ``id`` are the tie-breakers.

    ``loan_counts`` is the joined ``_loan_count_query`` subquery and is required for ``popularity``.
    """
    tie_breakers = [Book.title_key, Book.id]
    if sort == "popularity":
        assert loan_counts is not None
        return [sa.func.coalesce(loan_counts.c.loan_count, 0).desc(), *tie_breakers]
    if sort == "title":
        return tie_breakers
    if sort == "year_desc":
        return [Book.publication_year.desc(), *tie_breakers]
    if sort == "year_asc":
        return [Book.publication_year, *tie_breakers]
    return [sa.literal_column("score").desc(), *tie_breakers]


def _loan_counts_of(db: Session, book_ids: list[int]) -> dict[int, int]:
    if not book_ids:
        return {}
    return {book_id: count for book_id, count in db.execute(_loan_count_query(*book_ids))}


def _books_by_id(db: Session, book_ids: list[int]) -> dict[int, Book]:
    if not book_ids:
        return {}
    return {b.id: b for b in db.scalars(sa.select(Book).where(Book.id.in_(book_ids)))}


# --- Public API ----------------------------------------------------------------------------------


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
    tokens = tokens_of(q)
    conditions = _filter_conditions(
        tokens,
        author=author,
        publisher=publisher,
        language=language,
        year_from=year_from,
        year_to=year_to,
        classification_prefix=classification_prefix,
        branch_id=branch_id,
        available_only=available_only,
    )

    base = sa.select(Book.id.label("id"), Book.title_key.label("title_key"), _total_score(tokens).label("score")).join(
        Publisher, Publisher.id == Book.publisher_id
    )
    if conditions:
        base = base.where(*conditions)

    counts = _loan_count_query().subquery() if sort == "popularity" else None
    if counts is not None:
        base = base.outerjoin(counts, counts.c.book_id == Book.id)
    order = _order_by(sort, counts)

    total = db.scalar(sa.select(sa.func.count()).select_from(base.order_by(None).subquery())) or 0
    rows = db.execute(base.order_by(*order).limit(page.page_size).offset(page.offset)).all()

    book_ids = [r.id for r in rows]
    loan_counts = _loan_counts_of(db, book_ids)
    books = _books_by_id(db, book_ids)
    items = [
        SearchItemOut(book=book_out(db, books[r.id]), score=int(r.score), loan_count=loan_counts.get(r.id, 0))
        for r in rows
    ]
    return Page[SearchItemOut](items=items, page=page.page, page_size=page.page_size, total=total)
