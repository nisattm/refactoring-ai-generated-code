"""Copies: lookup, add, update, withdraw and repair (LIB-CAT-07 to LIB-CAT-11)."""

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
from lms.catalog.lookups import exists, resource_not_found
from lms.catalog.models import Book, Copy
from lms.catalog.release import release_copy
from lms.catalog.status import invalid_status, set_status
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.donations.rules import keep_until
from lms.inventory.usage import require_not_in_count
from lms.preservation.usage import require_no_open_job

# Statuses from which a copy can be withdrawn (LIB-CAT-10).
WITHDRAWABLE_STATUSES = ("available", "damaged", "lost", "missing")


def get_copy_or_404(db: Session, copy_id: int) -> Copy:
    copy = db.get(Copy, copy_id)
    if copy is None:
        raise resource_not_found("copy", copy_id)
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


def _record(db: Session, now: datetime.datetime, actor: User, event: str, copy: Copy, details: dict[str, Any]) -> None:
    record(db, at=now, event=event, actor_user_id=actor.id, entity_type="copy", entity_id=copy.id, details=details)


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
    if exists(db, Copy.id, Copy.barcode == barcode):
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
        donation_id=donation_id,
    )
    db.add(copy)
    db.flush()
    _record(
        db,
        now,
        actor,
        "copy_added",
        copy,
        {
            "book_id": book.id,
            "barcode": barcode,
            "home_branch_id": home_branch_id,
            "price": format(price, ".2f"),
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
        if copy.status != "available" or copy.current_branch_id != copy.home_branch_id:
            raise invalid_status(copy, "change of home branch")

    old = {name: getattr(copy, name) for name in fields}
    diff = changes(old, fields)
    for name, value in fields.items():
        setattr(copy, name, value)
    if "home_branch_id" in diff:
        copy.current_branch_id = copy.home_branch_id
    if diff:
        shown = {k: {f: (format(v, ".2f") if k == "price" else v) for f, v in d.items()} for k, d in diff.items()}
        _record(db, now, actor, "copy_updated", copy, shown)
    return copy


def _require_keep_period_over(copy: Copy, today: datetime.date) -> None:
    """LIB-DON-25: a donated copy that is not ``lost`` stays until its keep period ends."""
    if copy.donation_id is None or copy.status == "lost":
        return
    until = keep_until(copy.acquired_on)
    if today < until:
        raise Conflict(
            "A donated copy cannot be withdrawn during its keep period",
            code="DONATION_KEEP_PERIOD",
            details={"id": copy.id, "keep_until": until.isoformat()},
        )


def withdraw_copy(db: Session, now: datetime.datetime, actor: User, copy: Copy, reason: str) -> Copy:
    """LIB-CAT-10."""
    require_no_open_job(db, copy.id)  # LIB-PRE-28: before the status check
    require_not_in_count(db, copy.id)  # LIB-INV-13
    if copy.status not in WITHDRAWABLE_STATUSES:
        raise invalid_status(copy, "withdrawal")
    _require_keep_period_over(copy, now.date())
    set_status(copy, "withdrawn")
    copy.withdrawn_reason = reason
    copy.missing_since = None
    _record(db, now, actor, "copy_withdrawn", copy, {"reason": reason})
    return copy


def repair_copy(
    db: Session, now: datetime.datetime, actor: User, copy: Copy, holidays: Container[datetime.date]
) -> Copy:
    """LIB-CAT-11."""
    require_no_open_job(db, copy.id)  # LIB-PRE-28: before the status check
    if copy.status != "damaged":
        raise invalid_status(copy, "repair")
    _record(db, now, actor, "copy_repaired", copy, {})
    release_copy(db, copy, now, holidays, actor.id)
    return copy
