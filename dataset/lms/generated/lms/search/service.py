"""Business logic of module 9: catalog search (LIB-SRCH-01 to LIB-SRCH-08).

The whole search runs in SQL so that a catalog of 100,000 books stays fast: titles, authors and
publishers have stored normalized keys; subtitles are normalized by the ``lms_normalize`` SQL function.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.catalog.service import book_out
from lms.core.pagination import Page, PageParams
from lms.core.text import normalize
from lms.loans.models import Loan
from lms.search.schemas import SearchItemOut

SortKey = Literal["relevance", "title", "year_desc", "year_asc", "popularity"]

# LIB-SRCH-04: copies that do not make a book show up for a branch.
_NO_SHELF_STATUSES = ("lost", "withdrawn")

# LIB-SRCH-05: score values of the fields a token can match.
_SCORE_ISBN_EXACT = 10
_SCORE_TITLE = 3
_SCORE_AUTHOR = 2
_SCORE_SUBTITLE_OR_PUBLISHER = 1


# --- Text matching -------------------------------------------------------------------------------


def tokens_of(q: str | None) -> list[str]:
    """LIB-SRCH-02: the normalized white-space separated tokens of ``q``."""
    return [normalize(t) for t in (q or "").split()]


def _contains(column: sa.ColumnElement[str | None], needle: str) -> sa.ColumnElement[bool]:
    return sa.func.instr(column, needle) > 0


def _subtitle_contains(needle: str) -> sa.ColumnElement[bool]:
    return _contains(sa.func.lms_normalize(Book.subtitle), needle)


def _author_contains(needle: str) -> sa.ColumnElement[bool]:
    return sa.exists().where(
        BookAuthor.book_id == Book.id,
        Author.id == BookAuthor.author_id,
        _contains(Author.name_key, needle),
    )


def _publisher_contains(needle: str) -> sa.ColumnElement[bool]:
    return _contains(Publisher.name_key, needle)


def _token_match(token: str) -> sa.ColumnElement[bool]:
    return sa.or_(
        _contains(Book.title_key, token),
        _subtitle_contains(token),
        _author_contains(token),
        _publisher_contains(token),
        _contains(Book.isbn, token),
    )


# --- Scoring -------------------------------------------------------------------------------------


def _token_score(token: str) -> sa.ColumnElement[int]:
    """LIB-SRCH-05: the highest applicable value for one token."""
    return sa.case(
        (Book.isbn == token, _SCORE_ISBN_EXACT),
        (_contains(Book.title_key, token), _SCORE_TITLE),
        (_author_contains(token), _SCORE_AUTHOR),
        (sa.or_(_subtitle_contains(token), _publisher_contains(token)), _SCORE_SUBTITLE_OR_PUBLISHER),
        else_=0,
    )


def _total_score(tokens: Sequence[str]) -> sa.ColumnElement[int]:
    if not tokens:
        return sa.literal(0)
    return sum((_token_score(t) for t in tokens[1:]), _token_score(tokens[0]))


# --- Filters -------------------------------------------------------------------------------------


def _branch_conditions(branch_id: int | None, available_only: bool) -> list[sa.ColumnElement[bool]]:
    """LIB-SRCH-04: availability and branch filters, both decided by the copies of a book."""
    if available_only:
        copy_filter = [Copy.book_id == Book.id, Copy.status == "available"]
        if branch_id is not None:
            copy_filter.append(Copy.current_branch_id == branch_id)
        return [sa.exists().where(*copy_filter)]
    if branch_id is not None:
        return [
            sa.exists().where(
                Copy.book_id == Book.id,
                Copy.current_branch_id == branch_id,
                Copy.status.not_in(_NO_SHELF_STATUSES),
            )
        ]
    return []


def _filter_conditions(
    tokens: Sequence[str],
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
    conditions = [_token_match(t) for t in tokens]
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
    conditions.extend(_branch_conditions(branch_id, available_only))
    return conditions


# --- Popularity and ordering ---------------------------------------------------------------------


def _loan_counts_query() -> sa.Select:
    """Number of loans per book (over all its copies)."""
    return (
        sa.select(Copy.book_id.label("book_id"), sa.func.count(Loan.id).label("loan_count"))
        .join(Loan, Loan.copy_id == Copy.id)
        .group_by(Copy.book_id)
    )


def _loan_counts_for(db: Session, book_ids: Sequence[int]) -> dict[int, int]:
    if not book_ids:
        return {}
    rows = db.execute(_loan_counts_query().where(Copy.book_id.in_(book_ids)))
    return {row.book_id: row.loan_count for row in rows}


def _sort_order(sort: SortKey, counts: sa.Subquery | None) -> list[sa.ColumnElement]:
    tie_break = [Book.title_key, Book.id]
    if sort == "popularity":
        assert counts is not None
        return [sa.func.coalesce(counts.c.loan_count, 0).desc(), *tie_break]
    if sort == "title":
        return tie_break
    if sort == "year_desc":
        return [Book.publication_year.desc(), *tie_break]
    if sort == "year_asc":
        return [Book.publication_year, *tie_break]
    return [sa.literal_column("score").desc(), *tie_break]


# --- Entry point ---------------------------------------------------------------------------------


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

    query = sa.select(
        Book.id.label("id"), Book.title_key.label("title_key"), _total_score(tokens).label("score")
    ).join(Publisher, Publisher.id == Book.publisher_id)
    if conditions:
        query = query.where(*conditions)

    counts: sa.Subquery | None = None
    if sort == "popularity":
        counts = _loan_counts_query().subquery()
        query = query.outerjoin(counts, counts.c.book_id == Book.id)

    total = db.scalar(sa.select(sa.func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = db.execute(query.order_by(*_sort_order(sort, counts)).limit(page.page_size).offset(page.offset)).all()

    book_ids = [r.id for r in rows]
    loan_counts = _loan_counts_for(db, book_ids)
    books = {b.id: b for b in db.scalars(sa.select(Book).where(Book.id.in_(book_ids)))} if book_ids else {}
    items = [
        SearchItemOut(book=book_out(db, books[r.id]), score=int(r.score), loan_count=loan_counts.get(r.id, 0))
        for r in rows
    ]
    return Page[SearchItemOut](items=items, page=page.page, page_size=page.page_size, total=total)
