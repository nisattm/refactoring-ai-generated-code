"""Read helpers of module 21 shared by several files.

Imports only models, so that every other file of the module (also ``placement`` and ``usage``, which must stay
free of cycles) can use it.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book, Copy
from lms.courses.models import (
    ENROLLED,
    ITEM_REMOVED,
    LOAN_OPEN,
    Course,
    Enrollment,
    ReadingListItem,
    ReserveLoan,
)


def count_enrolled(db: Session, course_id: int) -> int:
    stmt = (
        sa.select(sa.func.count())
        .select_from(Enrollment)
        .where(Enrollment.course_id == course_id, Enrollment.status == ENROLLED)
    )
    return db.scalar(stmt) or 0


def count_items(db: Session, course_id: int) -> int:
    stmt = (
        sa.select(sa.func.count())
        .select_from(ReadingListItem)
        .where(ReadingListItem.course_id == course_id, ReadingListItem.status != ITEM_REMOVED)
    )
    return db.scalar(stmt) or 0


def is_enrolled(db: Session, course_id: int, member_id: int) -> bool:
    stmt = sa.select(Enrollment.id).where(
        Enrollment.course_id == course_id, Enrollment.member_id == member_id, Enrollment.status == ENROLLED
    )
    return db.scalar(stmt.limit(1)) is not None


def count_reserved(db: Session, item_id: int) -> int:
    stmt = (
        sa.select(sa.func.count())
        .select_from(Copy)
        .where(Copy.reserve_item_id == item_id, Copy.status == "on_reserve")
    )
    return db.scalar(stmt) or 0


def count_reserved_for_course(db: Session, course_id: int) -> int:
    stmt = (
        sa.select(sa.func.count())
        .select_from(Copy)
        .where(Copy.reserve_course_id == course_id, Copy.status == "on_reserve")
    )
    return db.scalar(stmt) or 0


def open_loan_ids(db: Session, *conditions: sa.ColumnElement[bool]) -> list[int]:
    stmt = sa.select(ReserveLoan.id).where(ReserveLoan.status == LOAN_OPEN, *conditions).order_by(ReserveLoan.id)
    return list(db.scalars(stmt))


def enrolled_member_ids(db: Session, course_id: int) -> list[int]:
    stmt = (
        sa.select(Enrollment.member_id)
        .where(Enrollment.course_id == course_id, Enrollment.status == ENROLLED)
        .order_by(Enrollment.id)
    )
    return list(db.scalars(stmt))


def open_loan_of_copy(db: Session, copy_id: int) -> ReserveLoan | None:
    """The open reserve loan of the copy, if any."""
    return db.scalar(sa.select(ReserveLoan).where(ReserveLoan.copy_id == copy_id, ReserveLoan.status == LOAN_OPEN))


def free_reserve_copy_conditions(item_id: int) -> list[sa.ColumnElement[bool]]:
    """Conditions on ``Copy``: on reserve for the item and without an open reserve loan."""
    on_loan = sa.select(ReserveLoan.id).where(ReserveLoan.copy_id == Copy.id, ReserveLoan.status == LOAN_OPEN)
    return [Copy.reserve_item_id == item_id, Copy.status == "on_reserve", ~on_loan.exists()]


def loan_labels(db: Session, loan: ReserveLoan) -> tuple[str, str]:
    """``(book title, course code)`` of a reserve loan; an empty string when one is missing."""
    title = db.scalar(
        sa.select(Book.title)
        .join(ReadingListItem, ReadingListItem.book_id == Book.id)
        .where(ReadingListItem.id == loan.item_id)
    )
    code = db.scalar(sa.select(Course.code).where(Course.id == loan.course_id))
    return title or "", code or ""
