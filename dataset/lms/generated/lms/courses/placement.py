"""Placing copies on reserve (LIB-CRS-13, LIB-CRS-19, LIB-CRS-22).

Imports no module that depends on the reservation module, so that the release procedure (LIB-RES-08) can use it.
"""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book, Copy
from lms.courses.common import audit
from lms.courses.models import (
    COURSE_ACTIVE,
    ITEM_ON_RESERVE,
    ITEM_REMOVED,
    ITEM_REQUESTED,
    KIND_REQUIRED,
    OPEN_COURSE_STATUSES,
    Course,
    ReadingListItem,
)
from lms.courses.queries import count_reserved, enrolled_member_ids
from lms.notifications.service import notify_course


def _announce_item(db: Session, now: datetime.datetime, item: ReadingListItem, course: Course) -> None:
    """Tell the enrolled members that the item has its first copy on reserve."""
    title = db.scalar(sa.select(Book.title).where(Book.id == item.book_id)) or f"book {item.book_id}"
    for member_id in enrolled_member_ids(db, course.id):
        notify_course(
            db,
            now,
            member_id,
            "reserve_item_available",
            f'"{title}" is now available on reserve for {course.code}.',
            course_id=course.id,
        )


def place_copy(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    copy: Copy,
    item: ReadingListItem,
    course: Course,
) -> None:
    """The effects of LIB-CRS-19: the copy and the item become ``on_reserve``; the enrolled members of an ``active``
    course are told when the item gets its first copy."""
    copy.status = "on_reserve"
    copy.reserve_item_id = item.id
    copy.reserve_course_id = course.id
    first = item.status == ITEM_REQUESTED
    item.status = ITEM_ON_RESERVE
    db.flush()
    audit(
        db,
        now,
        actor_user_id,
        "reserve_copy_placed",
        "copy",
        copy.id,
        {"item_id": item.id, "course_id": course.id, "book_id": copy.book_id},
    )
    if first and course.status == COURSE_ACTIVE:
        _announce_item(db, now, item, course)


def place_available_copies(
    db: Session, now: datetime.datetime, actor_user_id: int | None, item: ReadingListItem, course: Course
) -> None:
    """LIB-CRS-13: ``available`` copies of the book at the course's branch, in order of ``id``, up to
    ``copies_wanted``."""
    candidates = db.scalars(
        sa.select(Copy)
        .where(Copy.book_id == item.book_id, Copy.status == "available", Copy.current_branch_id == course.branch_id)
        .order_by(Copy.id)
    ).all()
    reserved = count_reserved(db, item.id)
    for copy in candidates:
        if reserved >= item.copies_wanted:
            break
        place_copy(db, now, actor_user_id, copy, item, course)
        reserved += 1


def place_on_release(db: Session, copy: Copy, now: datetime.datetime, actor_user_id: int | None) -> bool:
    """LIB-CRS-22: a copy that became free goes on reserve for the earliest ``required`` item of a ``draft`` or
    ``active`` course at the copy's branch that still wants copies. Returns whether the copy was placed."""
    if copy.current_branch_id is None:
        return False
    rows = db.execute(
        sa.select(ReadingListItem, Course)
        .join(Course, Course.id == ReadingListItem.course_id)
        .where(
            Course.branch_id == copy.current_branch_id,
            Course.status.in_(OPEN_COURSE_STATUSES),
            ReadingListItem.book_id == copy.book_id,
            ReadingListItem.kind == KIND_REQUIRED,
            ReadingListItem.status != ITEM_REMOVED,
        )
        .order_by(ReadingListItem.added_at, ReadingListItem.id)
    ).all()
    for item, course in rows:
        if count_reserved(db, item.id) < item.copies_wanted:
            place_copy(db, now, actor_user_id, copy, item, course)
            return True
    return False
