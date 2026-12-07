"""Closing and applying a count, reading lines (LIB-INV-14 to LIB-INV-19)."""

from __future__ import annotations

import datetime
from collections.abc import Container, Sequence

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.catalog.models import Book, Copy
from lms.catalog.release import release_copy
from lms.core.errors import Forbidden
from lms.inventory import rules
from lms.inventory.common import emit_count_event
from lms.inventory.counts import expected_ids, invalid_count_status, scanned_copy_ids, summary_of
from lms.inventory.missing import mark_missing, restore_copy
from lms.inventory.models import (
    COUNT_APPLIED,
    COUNT_CLOSED,
    COUNT_OPEN,
    OUTCOME_FOUND,
    OUTCOME_MISSING,
    OUTCOME_MOVED,
    SCAN_FOUND_LOST,
    SCAN_WRONG_BRANCH,
    InventoryCount,
    InventoryLine,
    InventoryScan,
)
from lms.inventory.schemas import LineOut, SummaryOut


def _outcome_of(copy: Copy, copy_id: int, scanned: set[int], branch_id: int) -> str:
    """LIB-INV-14: the outcome of an expected copy."""
    if copy_id in scanned:
        return OUTCOME_FOUND
    if rules.on_shelf(copy.status, copy.current_branch_id, branch_id):
        return OUTCOME_MISSING
    return OUTCOME_MOVED


def close_count(db: Session, now: datetime.datetime, actor: User, count: InventoryCount) -> SummaryOut:
    """LIB-INV-14, LIB-INV-15."""
    if count.status != COUNT_OPEN:
        raise invalid_count_status(count, "closing")
    scanned = scanned_copy_ids(db, count.id)
    expected = expected_ids(db, count.id)
    copies = {c.id: c for c in db.scalars(sa.select(Copy).where(Copy.id.in_(expected)))} if expected else {}
    for copy_id in expected:
        outcome = _outcome_of(copies[copy_id], copy_id, scanned, count.branch_id)
        db.add(InventoryLine(count_id=count.id, copy_id=copy_id, outcome=outcome))
    count.status = COUNT_CLOSED
    count.closed_at = now
    db.flush()
    summary = summary_of(db, count.id)
    assert summary is not None
    emit_count_event(db, now, actor, "inventory_count_closed", count, **summary.model_dump())
    return summary


def _lines_with_outcome(count_id: int, outcome: str) -> sa.ColumnElement[bool]:
    return sa.and_(InventoryLine.count_id == count_id, InventoryLine.outcome == outcome)


def line_list_stmt(count_id: int, outcome: str | None) -> sa.Select[tuple[InventoryLine, str, str, str | None]]:
    """LIB-INV-17."""
    conditions: list[sa.ColumnElement[bool]] = [InventoryLine.count_id == count_id]
    if outcome is not None:
        conditions.append(InventoryLine.outcome == outcome)
    return (
        sa.select(InventoryLine, Copy.barcode, Book.title, Copy.shelf_location)
        .join(Copy, Copy.id == InventoryLine.copy_id)
        .join(Book, Book.id == Copy.book_id)
        .where(*conditions)
        .order_by(InventoryLine.copy_id)
    )


def line_out(row: tuple[InventoryLine, str, str, str | None]) -> LineOut:
    line, barcode, title, shelf = row
    return LineOut(copy_id=line.copy_id, outcome=line.outcome, barcode=barcode, book_title=title, shelf_location=shelf)


def missing_line_count(db: Session, count_id: int) -> int:
    return (
        db.scalar(
            sa.select(sa.func.count()).select_from(InventoryLine).where(_lines_with_outcome(count_id, OUTCOME_MISSING))
        )
        or 0
    )


def _mark_missing_lines(db: Session, now: datetime.datetime, count: InventoryCount) -> int:
    """LIB-INV-18 step 1: the copies of the missing lines still on the shelf become ``missing``."""
    marked = 0
    missing_lines = db.scalars(
        sa.select(InventoryLine.copy_id)
        .where(_lines_with_outcome(count.id, OUTCOME_MISSING))
        .order_by(InventoryLine.copy_id)
    ).all()
    for copy_id in missing_lines:
        copy = db.get(Copy, copy_id)
        assert copy is not None
        if rules.on_shelf(copy.status, copy.current_branch_id, count.branch_id):
            mark_missing(db, now, copy)
            marked += 1
    return marked


def _restore_found_lost(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    count: InventoryCount,
    scans: Sequence[InventoryScan],
) -> int:
    """LIB-INV-18 step 2: the scanned ``missing`` or ``lost`` copies are restored."""
    found = 0
    for scan in scans:
        if scan.result == SCAN_FOUND_LOST and scan.copy_id is not None:
            copy = db.get(Copy, scan.copy_id)
            assert copy is not None
            if copy.status in rules.FOUND_ELIGIBLE_STATUSES:
                restore_copy(db, now, actor.id, holidays, copy, count.branch_id)
                scan.applied = True
                found += 1
    return found


def _relocate_wrong_branch(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    count: InventoryCount,
    scans: Sequence[InventoryScan],
) -> int:
    """LIB-INV-18 step 3: the scanned available copies of another branch are moved to the count's branch."""
    relocated = 0
    for scan in scans:
        if scan.result == SCAN_WRONG_BRANCH and scan.copy_id is not None:
            copy = db.get(Copy, scan.copy_id)
            assert copy is not None
            if copy.status == "available" and copy.current_branch_id != count.branch_id:
                copy.current_branch_id = count.branch_id
                db.flush()
                release_copy(db, copy, now, holidays, actor.id)
                scan.applied = True
                relocated += 1
    return relocated


def apply_count(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    count: InventoryCount,
) -> tuple[int, int, int]:
    """LIB-INV-18, LIB-INV-19: ``(missing_marked, found, relocated)``."""
    if missing_line_count(db, count.id) > rules.APPLY_ADMIN_LIMIT and actor.role != "admin":
        raise Forbidden(f"Only an admin applies a count with more than {rules.APPLY_ADMIN_LIMIT} missing copies")
    if count.status != COUNT_CLOSED:
        raise invalid_count_status(count, "applying")

    marked = _mark_missing_lines(db, now, count)
    scans = db.scalars(
        sa.select(InventoryScan)
        .where(InventoryScan.count_id == count.id, InventoryScan.result.in_((SCAN_FOUND_LOST, SCAN_WRONG_BRANCH)))
        .order_by(InventoryScan.id)
    ).all()
    found = _restore_found_lost(db, now, actor, holidays, count, scans)
    relocated = _relocate_wrong_branch(db, now, actor, holidays, count, scans)

    count.status = COUNT_APPLIED
    count.applied_at = now
    db.flush()
    emit_count_event(
        db, now, actor, "inventory_count_applied", count, missing_marked=marked, found=found, relocated=relocated
    )
    return marked, found, relocated
