"""Copies of books (LIB-CAT-07 to LIB-CAT-11)."""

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
from lms.catalog._common import audit, get_or_404, require_unique
from lms.catalog.models import Book, Copy
from lms.catalog.release import release_copy
from lms.catalog.status import AVAILABLE, WITHDRAWABLE_STATUSES, invalid_status, set_status
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.donations.rules import keep_until
from lms.inventory.usage import require_not_in_count
from lms.preservation.usage import require_no_open_job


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


def _format_price(price: Decimal) -> str:
    return format(price, ".2f")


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
    donation_id: int | None = None,
    release: bool = True,
) -> Copy:
    """LIB-CAT-07. Also used for received purchase-order lines (LIB-PUR-06) and donations (LIB-DON-19).
    ``release=False``: the caller releases the copy itself (LIB-SUG-30)."""
    require_active_branch(db, "home_branch_id", home_branch_id)
    require_unique(
        db,
        Copy.id,
        Copy.barcode,
        barcode,
        message="A copy with this barcode already exists",
        field="barcode",
    )
    copy = Copy(
        book_id=book.id,
        barcode=barcode,
        home_branch_id=home_branch_id,
        current_branch_id=home_branch_id,
        price=price,
        status=AVAILABLE,
        acquired_on=acquired_on,
        shelf_location=shelf_location,
        donation_id=donation_id,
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
            "price": _format_price(price),
            "acquired_on": acquired_on.isoformat(),
            "shelf_location": shelf_location,
        },
    )
    if release:
        release_copy(db, copy, now, holidays, actor.id)
    return copy


def update_copy(db: Session, now: datetime.datetime, actor: User, copy: Copy, fields: dict[str, Any]) -> Copy:
    """LIB-CAT-09. ``fields`` holds only the fields present in the request."""
    new_home = fields.get("home_branch_id")
    if new_home is not None and new_home != copy.home_branch_id:
        require_active_branch(db, "home_branch_id", new_home)
        if copy.status != AVAILABLE or copy.current_branch_id != copy.home_branch_id:
            raise invalid_status(copy, "change of home branch")

    old = {name: getattr(copy, name) for name in fields}
    diff = changes(old, fields)
    for name, value in fields.items():
        setattr(copy, name, value)
    if "home_branch_id" in diff:
        copy.current_branch_id = copy.home_branch_id
    if diff:
        audit(db, now, actor, "copy_updated", "copy", copy.id, _printable_changes(diff))
    return copy


def _printable_changes(diff: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The prices in ``diff`` as two-decimal strings, so the audit details are JSON."""
    return {
        field: {side: _format_price(value) if field == "price" else value for side, value in change.items()}
        for field, change in diff.items()
    }


def withdraw_copy(db: Session, now: datetime.datetime, actor: User, copy: Copy, reason: str) -> Copy:
    """LIB-CAT-10."""
    require_no_open_job(db, copy.id)  # LIB-PRE-28: before the status check
    require_not_in_count(db, copy.id)  # LIB-INV-13
    if copy.status not in WITHDRAWABLE_STATUSES:
        raise invalid_status(copy, "withdrawal")
    if copy.donation_id is not None and copy.status != "lost":  # LIB-DON-25
        until = keep_until(copy.acquired_on)
        if now.date() < until:
            raise Conflict(
                "A donated copy cannot be withdrawn during its keep period",
                code="DONATION_KEEP_PERIOD",
                details={"id": copy.id, "keep_until": until.isoformat()},
            )
    set_status(copy, "withdrawn")
    copy.withdrawn_reason = reason
    copy.missing_since = None
    audit(db, now, actor, "copy_withdrawn", "copy", copy.id, {"reason": reason})
    return copy


def repair_copy(
    db: Session, now: datetime.datetime, actor: User, copy: Copy, holidays: Container[datetime.date]
) -> Copy:
    """LIB-CAT-11."""
    require_no_open_job(db, copy.id)  # LIB-PRE-28: before the status check
    if copy.status != "damaged":
        raise invalid_status(copy, "repair")
    audit(db, now, actor, "copy_repaired", "copy", copy.id, {})
    release_copy(db, copy, now, holidays, actor.id)
    return copy
