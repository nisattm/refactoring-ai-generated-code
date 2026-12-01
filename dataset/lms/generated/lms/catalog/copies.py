"""Physical copies (LIB-CAT-07 to LIB-CAT-11)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.service import require_active_branch
from lms.catalog.lookup import audit, not_found
from lms.catalog.models import Book, Copy
from lms.catalog.release import release_copy
from lms.catalog.status import invalid_status, set_status
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.core.money import format_amount


def get_copy_or_404(db: Session, copy_id: int) -> Copy:
    copy = db.get(Copy, copy_id)
    if copy is None:
        raise not_found("copy", copy_id)
    return copy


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
    if db.scalar(sa.select(Copy.id).where(Copy.barcode == barcode)) is not None:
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
    audit(
        db,
        now,
        actor,
        "copy_added",
        "copy",
        copy.id,
        {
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
        shown = {k: {f: (format_amount(v) if k == "price" else v) for f, v in d.items()} for k, d in diff.items()}
        audit(db, now, actor, "copy_updated", "copy", copy.id, shown)
    return copy


def withdraw_copy(db: Session, now: datetime.datetime, actor: User, copy: Copy, reason: str) -> Copy:
    """LIB-CAT-10."""
    if copy.status not in ("available", "damaged", "lost"):
        raise invalid_status(copy, "withdrawal")
    set_status(copy, "withdrawn")
    copy.withdrawn_reason = reason
    audit(db, now, actor, "copy_withdrawn", "copy", copy.id, {"reason": reason})
    return copy


def repair_copy(
    db: Session, now: datetime.datetime, actor: User, copy: Copy, holidays: Container[datetime.date]
) -> Copy:
    """LIB-CAT-11."""
    if copy.status != "damaged":
        raise invalid_status(copy, "repair")
    audit(db, now, actor, "copy_repaired", "copy", copy.id, {})
    release_copy(db, copy, now, holidays, actor.id)
    return copy
