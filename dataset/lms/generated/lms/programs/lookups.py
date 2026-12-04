"""Small id-to-text lookups shared by the reading functions of module 26."""

from __future__ import annotations

from collections.abc import Iterable

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book
from lms.members.models import Member


def book_titles(db: Session, book_ids: Iterable[int]) -> dict[int, str]:
    """``{book id: title}`` of the given books."""
    ids = set(book_ids)
    if not ids:
        return {}
    return dict(db.execute(sa.select(Book.id, Book.title).where(Book.id.in_(ids))).tuples().all())


def member_names(db: Session, member_ids: Iterable[int]) -> dict[int, str]:
    """``{member id: full name}`` of the given members."""
    ids = set(member_ids)
    if not ids:
        return {}
    return dict(db.execute(sa.select(Member.id, Member.full_name).where(Member.id.in_(ids))).tuples().all())
