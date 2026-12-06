"""Display lookups of reserve loans (book title of the item, code of the course)."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book
from lms.courses.models import Course, ReadingListItem, ReserveLoan


def loan_book_title(db: Session, loan: ReserveLoan) -> str:
    stmt = (
        sa.select(Book.title)
        .join(ReadingListItem, ReadingListItem.book_id == Book.id)
        .where(ReadingListItem.id == loan.item_id)
    )
    return db.scalar(stmt) or ""


def loan_course_code(db: Session, loan: ReserveLoan) -> str:
    return db.scalar(sa.select(Course.code).where(Course.id == loan.course_id)) or ""
