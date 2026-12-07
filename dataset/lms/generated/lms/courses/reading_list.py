"""Reading lists (LIB-CRS-12 to LIB-CRS-18)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.catalog.models import Book, Copy
from lms.catalog.service import is_lendable
from lms.core.errors import ValidationFailed
from lms.courses import placement
from lms.courses.common import audit, error, require_course_not_closed, require_item_not_removed
from lms.courses.models import (
    ITEM_REMOVED,
    ITEM_REQUESTED,
    KIND_REQUIRED,
    LOAN_OPEN,
    Course,
    ReadingListItem,
    ReserveLoan,
)
from lms.courses.queries import count_items, count_reserved, free_reserve_copy_conditions, open_loan_ids
from lms.courses.reserve import take_all_off_reserve
from lms.courses.rules import MAX_ITEMS
from lms.courses.schemas import ItemOut, item_fields

# --- representation ---------------------------------------------------------------------------


def available_now(db: Session, item_id: int) -> int:
    """Copies on reserve for the item without an open reserve loan."""
    stmt = sa.select(sa.func.count()).select_from(Copy).where(*free_reserve_copy_conditions(item_id))
    return db.scalar(stmt) or 0


def item_out(db: Session, item: ReadingListItem) -> ItemOut:
    title = db.scalar(sa.select(Book.title).where(Book.id == item.book_id)) or ""
    free = available_now(db, item.id)
    next_due = None
    if free == 0:
        next_due = db.scalar(
            sa.select(sa.func.min(ReserveLoan.due_at)).where(
                ReserveLoan.item_id == item.id, ReserveLoan.status == LOAN_OPEN
            )
        )
    return item_fields(
        item,
        book_title=title,
        copies_on_reserve=count_reserved(db, item.id),
        available_now=free,
        next_due_at=next_due,
    )


def list_items(db: Session, course_id: int, *, include_removed: bool = False) -> list[ReadingListItem]:
    """LIB-CRS-17."""
    stmt = sa.select(ReadingListItem).where(ReadingListItem.course_id == course_id)
    if not include_removed:
        stmt = stmt.where(ReadingListItem.status != ITEM_REMOVED)
    # Removed items come last, in ``id`` order (their position is null).
    stmt = stmt.order_by(ReadingListItem.status == ITEM_REMOVED, ReadingListItem.position, ReadingListItem.id)
    return list(db.scalars(stmt))


def _details(item: ReadingListItem) -> dict[str, Any]:
    return {
        "kind": item.kind,
        "loan_period": item.loan_period,
        "copies_wanted": item.copies_wanted,
        "note": item.note,
    }


# --- LIB-CRS-12, LIB-CRS-13 ---------------------------------------------------------------------


def _check_can_add(db: Session, course: Course, fields: dict[str, Any]) -> int:
    """The checks of LIB-CRS-12, in order. Returns the number of items on the list."""
    require_course_not_closed(course)
    book_id = fields["book_id"]
    if db.get(Book, book_id) is None:
        raise ValidationFailed.single("book_id", f"book {book_id} does not exist")
    if not is_lendable(db, book_id):
        raise error("BOOK_NOT_LENDABLE", "The book has no copy that can be lent", book_id=book_id)
    current = db.scalar(
        sa.select(ReadingListItem.id).where(
            ReadingListItem.course_id == course.id,
            ReadingListItem.book_id == book_id,
            ReadingListItem.status != ITEM_REMOVED,
        )
    )
    if current is not None:
        raise error("DUPLICATE_ITEM", "The book is already on the reading list", item_id=current)
    count = count_items(db, course.id)
    if count >= MAX_ITEMS:
        raise error("READING_LIST_FULL", "The reading list is full", limit=MAX_ITEMS)
    return count


def add_item(
    db: Session, now: datetime.datetime, actor: User, course: Course, fields: dict[str, Any]
) -> ReadingListItem:
    count = _check_can_add(db, course, fields)
    item = ReadingListItem(course_id=course.id, position=count + 1, status=ITEM_REQUESTED, added_at=now, **fields)
    db.add(item)
    db.flush()
    audit(
        db,
        now,
        actor.id,
        "reading_list_item_added",
        "reading_list_item",
        item.id,
        {"course_id": course.id, "book_id": fields["book_id"], "position": item.position, **_details(item)},
    )
    if item.kind == KIND_REQUIRED:
        placement.place_available_copies(db, now, actor.id, item, course)
    return item


# --- LIB-CRS-14 ---------------------------------------------------------------------------------


def update_item(
    db: Session, now: datetime.datetime, actor: User, item: ReadingListItem, fields: dict[str, Any]
) -> ReadingListItem:
    require_item_not_removed(item)
    wanted = fields.get("copies_wanted")
    if wanted is not None:
        reserved = count_reserved(db, item.id)
        if wanted < reserved:
            raise error(
                "COPIES_WANTED_BELOW_RESERVE", "copies_wanted is below the copies on reserve", on_reserve=reserved
            )
    old = _details(item)
    for name, value in fields.items():
        setattr(item, name, value)
    audit(
        db,
        now,
        actor.id,
        "reading_list_item_updated",
        "reading_list_item",
        item.id,
        changes(old, _details(item)),
    )
    return item


# --- LIB-CRS-15 ---------------------------------------------------------------------------------


def order_items(db: Session, course: Course, item_ids: list[int]) -> list[ReadingListItem]:
    items = list_items(db, course.id)
    if sorted(item_ids) != sorted(i.id for i in items):
        raise ValidationFailed.single(
            "item_ids", "item_ids must contain every item of the course that is not removed exactly once"
        )
    by_id = {i.id: i for i in items}
    for position, item_id in enumerate(item_ids, start=1):
        by_id[item_id].position = position
    db.flush()
    return [by_id[i] for i in item_ids]


# --- LIB-CRS-16 ---------------------------------------------------------------------------------


def _close_position_gap(db: Session, course_id: int, old_position: int) -> None:
    """Move the items behind a removed position one place forward."""
    later = db.scalars(
        sa.select(ReadingListItem).where(
            ReadingListItem.course_id == course_id,
            ReadingListItem.status != ITEM_REMOVED,
            ReadingListItem.position > old_position,
        )
    ).all()
    for other in later:
        assert other.position is not None
        other.position -= 1


def remove_item(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], item: ReadingListItem
) -> ReadingListItem:
    require_item_not_removed(item)
    loan_ids = open_loan_ids(db, ReserveLoan.item_id == item.id)
    if loan_ids:
        raise error("RESERVE_COPY_ON_LOAN", "A copy of the item is on a reserve loan", loan_ids=loan_ids)
    take_all_off_reserve(db, now, actor.id, holidays, Copy.reserve_item_id == item.id)
    old_position = item.position
    item.status = ITEM_REMOVED
    item.position = None
    db.flush()
    if old_position is not None:
        _close_position_gap(db, item.course_id, old_position)
    audit(
        db,
        now,
        actor.id,
        "reading_list_item_removed",
        "reading_list_item",
        item.id,
        {"course_id": item.course_id, "book_id": item.book_id},
    )
    return item
