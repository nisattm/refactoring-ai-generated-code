"""Counts over the models of module 21 that several parts of the module share (29.1).

Imports only models, so that every other file of the module (and the lookups in ``usage``) can use it without import
cycles."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.courses.models import Enrollment, ReadingListItem, ReserveLoan


def count_enrolled(db: Session, course_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(Enrollment).where(
        Enrollment.course_id == course_id, Enrollment.status == "enrolled"
    )
    return db.scalar(stmt) or 0


def count_items(db: Session, course_id: int) -> int:
    """Reading list items of the course that are not removed."""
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


def copy_not_on_loan() -> sa.ColumnElement[bool]:
    """Condition on ``Copy``: no open reserve loan of the copy."""
    on_loan = sa.select(ReserveLoan.id).where(ReserveLoan.copy_id == Copy.id, ReserveLoan.status == "open")
    return ~on_loan.exists()
