"""Counts of module 21 (section 29.1).

Imports only models, so that every other file of the module and other modules can use it without import cycles.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.courses.models import Enrollment, ReadingListItem, ReserveLoan


def count_reserved(db: Session, item_id: int) -> int:
    """Copies on reserve for the item."""
    stmt = sa.select(sa.func.count()).select_from(Copy).where(Copy.reserve_item_id == item_id, Copy.status == "on_reserve")
    return db.scalar(stmt) or 0


def count_reserved_for_course(db: Session, course_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(Copy).where(
        Copy.reserve_course_id == course_id, Copy.status == "on_reserve"
    )
    return db.scalar(stmt) or 0


def _free_copy_conditions(item_id: int) -> tuple[sa.ColumnElement[bool], ...]:
    """Copies on reserve for the item that have no open reserve loan."""
    on_loan = sa.select(ReserveLoan.id).where(ReserveLoan.copy_id == Copy.id, ReserveLoan.status == "open")
    return Copy.reserve_item_id == item_id, Copy.status == "on_reserve", ~on_loan.exists()


def count_free(db: Session, item_id: int) -> int:
    """Copies on reserve for the item without an open reserve loan."""
    stmt = sa.select(sa.func.count()).select_from(Copy).where(*_free_copy_conditions(item_id))
    return db.scalar(stmt) or 0


def has_free_copy_besides(db: Session, item_id: int, copy_id: int) -> bool:
    stmt = sa.select(Copy.id).where(*_free_copy_conditions(item_id), Copy.id != copy_id).limit(1)
    return db.scalar(stmt) is not None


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
