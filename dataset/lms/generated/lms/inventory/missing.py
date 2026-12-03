"""Missing and found copies, and the processing run that expires counts and writes off long-missing copies."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.service import require_active_branch
from lms.catalog.models import Copy
from lms.catalog.release import release_copy
from lms.catalog.status import invalid_status, set_status
from lms.courses.models import ReadingListItem
from lms.courses.reserve import refresh_item_status
from lms.inventory import rules
from lms.inventory.models import InventoryCount
from lms.notifications.service import notify_reservation
from lms.reservations.models import Reservation


class ProcessResult(NamedTuple):
    expired_counts: int
    marked_lost: int


def _release_hold(db: Session, now: datetime.datetime, copy: Copy) -> None:
    """The ready reservation of a copy that was on hold goes back to ``waiting`` and its customer is told."""
    reservation = db.scalar(
        sa.select(Reservation).where(Reservation.copy_id == copy.id, Reservation.status == "ready")
    )
    if reservation is None:
        return
    reservation.status = "waiting"
    reservation.copy_id = None
    reservation.ready_on = None
    reservation.hold_until = None
    db.flush()
    notify_reservation(db, now, "reservation_delayed", reservation)


def _leave_reserve(db: Session, copy: Copy) -> None:
    """A copy that was on course reserve leaves it: clear the reserve fields and refresh the reading list item."""
    item_id = copy.reserve_item_id
    copy.reserve_item_id = None
    copy.reserve_course_id = None
    db.flush()
    item = db.get(ReadingListItem, item_id) if item_id is not None else None
    if item is not None:
        refresh_item_status(db, item)


def mark_missing(db: Session, now: datetime.datetime, copy: Copy) -> None:
    """Applying a count, first step: a copy with a shelf status becomes ``missing``.

    A copy that was on hold gives up its ready reservation; a copy that was on course reserve leaves it."""
    was = copy.status
    set_status(copy, rules.COPY_MISSING)
    copy.missing_since = now.date()
    db.flush()
    if was == rules.COPY_ON_HOLD:
        _release_hold(db, now, copy)
    elif was == rules.COPY_ON_RESERVE:
        _leave_reserve(db, copy)


def restore_copy(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    holidays: Container[datetime.date],
    copy: Copy,
    branch_id: int,
) -> None:
    """Applying a count, second step, and marking a copy as found: a ``missing`` or ``lost`` copy is at
    ``branch_id`` again and is released, so that a waiting reservation can take it."""
    # From ``lost`` as well as from ``missing``; the release procedure decides on the next status.
    copy.status = rules.COPY_AVAILABLE
    copy.current_branch_id = branch_id
    copy.missing_since = None
    db.flush()
    release_copy(db, copy, now, holidays, actor_user_id)


def found_copy(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    copy: Copy,
    branch_id: int,
) -> Copy:
    """Staff mark a ``missing`` or ``lost`` copy as found at an active branch."""
    require_active_branch(db, "branch_id", branch_id)
    if copy.status not in rules.LOST_STATUSES:
        raise invalid_status(copy, "marking as found")
    previous = copy.status
    restore_copy(db, now, actor.id, holidays, copy, branch_id)
    record(
        db,
        at=now,
        event=rules.EVENT_COPY_FOUND,
        actor_user_id=actor.id,
        entity_type="copy",
        entity_id=copy.id,
        details={"branch_id": branch_id, "previous_status": previous},
    )
    return copy


def _cancel_stale_counts(db: Session, now: datetime.datetime) -> list[InventoryCount]:
    """Cancel the open counts that were started too long ago."""
    limit = now - datetime.timedelta(days=rules.COUNT_EXPIRY_DAYS)
    stale = db.scalars(
        sa.select(InventoryCount)
        .where(InventoryCount.status == rules.COUNT_OPEN, InventoryCount.started_at < limit)
        .order_by(InventoryCount.id)
    ).all()
    for count in stale:
        count.cancel(rules.CANCEL_EXPIRED)
    return list(stale)


def _write_off_long_missing(db: Session, now: datetime.datetime) -> list[Copy]:
    """Copies that have been missing for long become ``lost`` and have no branch."""
    cutoff = now.date() - datetime.timedelta(days=rules.MISSING_LOST_DAYS)
    long_missing = db.scalars(
        sa.select(Copy).where(Copy.status == rules.COPY_MISSING, Copy.missing_since <= cutoff).order_by(Copy.id)
    ).all()
    for copy in long_missing:
        set_status(copy, rules.COPY_LOST)
        copy.current_branch_id = None
        copy.missing_since = None
    return list(long_missing)


def process(db: Session, now: datetime.datetime, actor: User) -> ProcessResult:
    """The processing run: cancel stale counts and write off long-missing copies."""
    stale = _cancel_stale_counts(db, now)
    long_missing = _write_off_long_missing(db, now)
    db.flush()
    record(
        db,
        at=now,
        event="inventory_processed",
        actor_user_id=actor.id,
        entity_type="inventory",
        entity_id=None,
        details={
            "expired_counts": len(stale),
            "marked_lost": len(long_missing),
            "count_ids": [c.id for c in stale],
            "copy_ids": [c.id for c in long_missing],
        },
    )
    return ProcessResult(len(stale), len(long_missing))
