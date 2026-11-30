"""Physical copies of books (LIB-CAT-07 to LIB-CAT-11)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.service import require_active_branch
from lms.catalog.lookups import get_or_404, is_taken
from lms.catalog.models import Book, Copy
from lms.catalog.release import release_copy
from lms.catalog.status import WITHDRAWABLE_STATUSES, invalid_status, set_status
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.core.money import format_amount


def get_copy_or_404(db: Session, copy_id: int) -> Copy:
    return get_or_404(db, Copy, "copy", copy_id)


def get_copy_by_barcode_or_404(db: Session, barcode: str) -> Copy:
    copy = db.scalar(sa.select(Copy).where(Copy.barcode == barcode.upper()))
    if copy is None:
        raise NotFound(f"No copy has barcode {barcode}", details={"resource": "copy", "barcode": barcode})
    return copy


def check_acquired_on(acquired_on: datetime.date, today: datetime.date) -> None:
    """Part of the request validation (422): not after today."""
    if acquired_on > today:
        raise ValidationFailed.single("acquired_on", "acquired_on must not be after today")


def add_copy(
    db: Session,
    now: datetime.datetime,
    actor: User,
    book: Book,
    *,
    barcode: str,
    home_branch_id: int,
    price: Decimal,
    acquired_on: datetime.date,
    shelf_location: str | None,
    holidays: Container[datetime.date],
) -> Copy:
    """LIB-CAT-07. Also used for received purchase-order lines (LIB-PUR-06)."""
    require_active_branch(db, "home_branch_id", home_branch_id)
    if is_taken(db, Copy.id, Copy.barcode, barcode):
        raise Conflict("A copy with this barcode already exists", details={"field": "barcode"})
    copy = Copy(
        book_id=book.id,
        barcode=barcode,
        home_branch_id=home_branch_id,
        current_branch_id=home_branch_id,
        price=price,
        status="available",
        acquired_on=acquired_on,
        shelf_location=shelf_location,
    )
    db.add(copy)
    db.flush()
    record(
        db,
        at=now,
        event="copy_added",
        actor_user_id=actor.id,
        entity_type="copy",
        entity_id=copy.id,
        details={
            "book_id": book.id,
            "barcode": barcode,
            "home_branch_id": home_branch_id,
            "price": format_amount(price),
            "acquired_on": acquired_on.isoformat(),
            "shelf_location": shelf_location,
        },
    )
    release_copy(db, copy, now, holidays, actor.id)
    return copy


def update_copy(db: Session, now: datetime.datetime, actor: User, copy: Copy, fields: dict[str, Any]) -> Copy:
    """LIB-CAT-09. ``fields`` holds only the fields present in the request."""
    new_home = fields.get("home_branch_id")
    if new_home is not None and new_home != copy.home_branch_id:
        require_active_branch(db, "home_branch_id", new_home)
        if copy.status != "available" or copy.current_branch_id != copy.home_branch_id:
            raise invalid_status(copy, "change of home branch")

    old = {name: getattr(copy, name) for name in fields}
    diff = changes(old, fields)
    for name, value in fields.items():
        setattr(copy, name, value)
    if "home_branch_id" in diff:
        copy.current_branch_id = copy.home_branch_id
    if diff:
        record(
            db,
            at=now,
            event="copy_updated",
            actor_user_id=actor.id,
            entity_type="copy",
            entity_id=copy.id,
            details=_printable_changes(diff),
        )
    return copy


def _printable_changes(diff: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Audit details of a copy update: prices are written as two-decimal strings."""
    return {
        field: {side: format_amount(v) if field == "price" else v for side, v in change.items()}
        for field, change in diff.items()
    }


def withdraw_copy(db: Session, now: datetime.datetime, actor: User, copy: Copy, reason: str) -> Copy:
    """LIB-CAT-10."""
    if copy.status not in WITHDRAWABLE_STATUSES:
        raise invalid_status(copy, "withdrawal")
    set_status(copy, "withdrawn")
    copy.withdrawn_reason = reason
    record(
        db,
        at=now,
        event="copy_withdrawn",
        actor_user_id=actor.id,
        entity_type="copy",
        entity_id=copy.id,
        details={"reason": reason},
    )
    return copy


def repair_copy(
    db: Session, now: datetime.datetime, actor: User, copy: Copy, holidays: Container[datetime.date]
) -> Copy:
    """LIB-CAT-11."""
    if copy.status != "damaged":
        raise invalid_status(copy, "repair")
    record(db, at=now, event="copy_repaired", actor_user_id=actor.id, entity_type="copy", entity_id=copy.id, details={})
    release_copy(db, copy, now, holidays, actor.id)
    return copy
