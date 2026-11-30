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
_SCORE_ISBN = 10
_SCORE_TITLE = 3
_SCORE_AUTHOR = 2
_SCORE_OTHER = 1


# --- matching ---------------------------------------------------------------------------------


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


def tokens_of(q: str | None) -> list[str]:
    """LIB-SRCH-02: the normalized white-space separated tokens of ``q``."""
    return [normalize(t) for t in (q or "").split()]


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
        (Book.isbn == token, _SCORE_ISBN),
        (_title_contains(token), _SCORE_TITLE),
        (_author_contains(token), _SCORE_AUTHOR),
        (sa.or_(_subtitle_contains(token), _publisher_contains(token)), _SCORE_OTHER),
        else_=0,
    )


def _total_score(tokens: list[str]) -> sa.ColumnElement[int]:
    if not tokens:
        return sa.literal(0)
    return sum((_token_score(t) for t in tokens[1:]), _token_score(tokens[0]))


# --- filters ----------------------------------------------------------------------------------


def _copy_condition(*, available_only: bool, branch_id: int | None) -> sa.ColumnElement[bool] | None:
    """LIB-SRCH-04: the copy-based filter, or ``None`` when neither option is given."""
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
    conditions: list[sa.ColumnElement[bool]] = []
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
    copy_condition = _copy_condition(available_only=available_only, branch_id=branch_id)
    if copy_condition is not None:
        conditions.append(copy_condition)
    return conditions


# --- loan counts and ordering -----------------------------------------------------------------


def _loan_count_query() -> sa.Select:
    return (
        sa.select(Copy.book_id.label("book_id"), sa.func.count(Loan.id).label("loan_count"))
        .join(Loan, Loan.copy_id == Copy.id)
        .group_by(Copy.book_id)
    )


def _loan_counts_for(db: Session, book_ids: list[int]) -> dict[int, int]:
    if not book_ids:
        return {}
    query = _loan_count_query().where(Copy.book_id.in_(book_ids))
    return {row.book_id: row.loan_count for row in db.execute(query)}


def _ordered(base: sa.Select, sort: SortKey) -> sa.Select:
    """Apply the sort order of LIB-SRCH-06; ties are broken by title key and id."""
    tie_break = [Book.title_key, Book.id]
    if sort == "popularity":
        counts = _loan_count_query().subquery()
        return base.outerjoin(counts, counts.c.book_id == Book.id).order_by(
            sa.func.coalesce(counts.c.loan_count, 0).desc(), *tie_break
        )
    if sort == "title":
        return base.order_by(*tie_break)
    if sort == "year_desc":
        return base.order_by(Book.publication_year.desc(), *tie_break)
    if sort == "year_asc":
        return base.order_by(Book.publication_year, *tie_break)
    return base.order_by(sa.literal_column("score").desc(), *tie_break)


# --- public API -------------------------------------------------------------------------------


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
    conditions = [_token_match(t) for t in tokens]
    conditions += _filter_conditions(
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

    total = db.scalar(sa.select(sa.func.count()).select_from(base.subquery())) or 0
    rows = db.execute(_ordered(base, sort).limit(page.page_size).offset(page.offset)).all()

    book_ids = [r.id for r in rows]
    books = {b.id: b for b in db.scalars(sa.select(Book).where(Book.id.in_(book_ids)))} if book_ids else {}
    loan_counts = _loan_counts_for(db, book_ids)
    items = [
        SearchItemOut(book=book_out(db, books[r.id]), score=int(r.score), loan_count=loan_counts.get(r.id, 0))
        for r in rows
    ]
    return Page[SearchItemOut](items=items, page=page.page, page_size=page.page_size, total=total)
