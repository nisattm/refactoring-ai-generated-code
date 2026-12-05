"""Small lookups and counts on the models of module 21, shared by the other files of the package.

Imports only models, so that every other file of the package can use it without import cycles.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book, Copy
from lms.courses.models import Course, Enrollment, ReadingListItem, ReserveLoan


def count_enrolled(db: Session, course_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(Enrollment).where(
        Enrollment.course_id == course_id, Enrollment.status == "enrolled"
    )
    return db.scalar(stmt) or 0


def count_items(db: Session, course_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(ReadingListItem).where(
        ReadingListItem.course_id == course_id, ReadingListItem.status != "removed"
    )
    return db.scalar(stmt) or 0


def count_reserved(db: Session, item_id: int) -> int:
    """Copies on reserve for the item."""
    stmt = sa.select(sa.func.count()).select_from(Copy).where(Copy.reserve_item_id == item_id, Copy.status == "on_reserve")
    return db.scalar(stmt) or 0


def count_reserved_for_course(db: Session, course_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(Copy).where(
        Copy.reserve_course_id == course_id, Copy.status == "on_reserve"
    )
    return db.scalar(stmt) or 0


def is_enrolled(db: Session, course_id: int, member_id: int) -> bool:
    stmt = sa.select(Enrollment.id).where(
        Enrollment.course_id == course_id, Enrollment.member_id == member_id, Enrollment.status == "enrolled"
    )
    return db.scalar(stmt.limit(1)) is not None


def enrolled_member_ids(db: Session, course_id: int) -> list[int]:
    stmt = (
        sa.select(Enrollment.member_id)
        .where(Enrollment.course_id == course_id, Enrollment.status == "enrolled")
        .order_by(Enrollment.id)
    )
    return list(db.scalars(stmt))


def open_loan_ids(db: Session, *conditions: sa.ColumnElement[bool]) -> list[int]:
    stmt = sa.select(ReserveLoan.id).where(ReserveLoan.status == "open", *conditions).order_by(ReserveLoan.id)
    return list(db.scalars(stmt))


def copy_not_on_loan() -> sa.ColumnElement[bool]:
    """Condition on ``Copy``: no open reserve loan for the copy."""
    on_loan = sa.select(ReserveLoan.id).where(ReserveLoan.copy_id == Copy.id, ReserveLoan.status == "open")
    return ~on_loan.exists()


def item_book_title(db: Session, item_id: int) -> str:
    """Title of the book of a reading list item, ``""`` when there is none."""
    stmt = (
        sa.select(Book.title)
        .join(ReadingListItem, ReadingListItem.book_id == Book.id)
        .where(ReadingListItem.id == item_id)
    )
    return db.scalar(stmt) or ""


def course_code(db: Session, course_id: int) -> str:
    return db.scalar(sa.select(Course.code).where(Course.id == course_id)) or ""
