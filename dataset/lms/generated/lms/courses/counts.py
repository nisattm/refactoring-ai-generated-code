"""Counts of the entities of 29.1. Imports only models, so that every other file of the module can use it."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.courses.models import Enrollment, ReadingListItem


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
    stmt = sa.select(sa.func.count()).select_from(Copy).where(Copy.reserve_item_id == item_id, Copy.status == "on_reserve")
    return db.scalar(stmt) or 0


def count_reserved_for_course(db: Session, course_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(Copy).where(
        Copy.reserve_course_id == course_id, Copy.status == "on_reserve"
    )
    return db.scalar(stmt) or 0
