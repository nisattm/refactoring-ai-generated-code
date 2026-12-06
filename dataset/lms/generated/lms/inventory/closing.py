"""Closing and applying a count, reading lines (LIB-INV-14 to LIB-INV-19)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.catalog.models import Book, Copy
from lms.catalog.release import release_copy
from lms.core.errors import Forbidden
from lms.inventory import rules
from lms.inventory.counts import invalid_count_status
from lms.inventory.events import emit_count_event
from lms.inventory.missing import mark_missing, restore_copy
from lms.inventory.models import InventoryCount, InventoryLine, InventoryScan
from lms.inventory.queries import expected_ids, missing_line_count, scanned_copy_ids, summary_of
from lms.inventory.schemas import LineOut, SummaryOut


def _on_shelf_of(copy: Copy, count: InventoryCount) -> bool:
    """The copy still has a shelf status at the branch of the count."""
    return copy.status in rules.SHELF_STATUSES and copy.current_branch_id == count.branch_id


def _outcome_of(copy: Copy, count: InventoryCount, scanned: set[int]) -> str:
    """LIB-INV-14: the outcome of an expected copy."""
    if copy.id in scanned:
        return rules.OUTCOME_FOUND
    if _on_shelf_of(copy, count):
        return rules.OUTCOME_MISSING
    return rules.OUTCOME_MOVED


def close_count(db: Session, now: datetime.datetime, actor: User, count: InventoryCount) -> SummaryOut:
    """LIB-INV-14, LIB-INV-15."""
    if count.status != rules.STATUS_OPEN:
        raise invalid_count_status(count, "closing")
    scanned = scanned_copy_ids(db, count.id)
    expected = expected_ids(db, count.id)
    copies = {c.id: c for c in db.scalars(sa.select(Copy).where(Copy.id.in_(expected)))} if expected else {}
    db.add_all(
        InventoryLine(count_id=count.id, copy_id=copy_id, outcome=_outcome_of(copies[copy_id], count, scanned))
        for copy_id in expected
    )
    count.status = rules.STATUS_CLOSED
    count.closed_at = now
    db.flush()
    summary = summary_of(db, count.id)
    assert summary is not None
    emit_count_event(db, now, actor, "inventory_count_closed", count, **summary.model_dump())
    return summary


def line_list_stmt(count_id: int, outcome: str | None) -> sa.Select[tuple[InventoryLine, str, str, str | None]]:
    """LIB-INV-17."""
    stmt = (
        sa.select(InventoryLine, Copy.barcode, Book.title, Copy.shelf_location)
        .join(Copy, Copy.id == InventoryLine.copy_id)
        .join(Book, Book.id == Copy.book_id)
        .where(InventoryLine.count_id == count_id)
        .order_by(InventoryLine.copy_id)
    )
    if outcome is not None:
        stmt = stmt.where(InventoryLine.outcome == outcome)
    return stmt


def line_out(row: tuple[InventoryLine, str, str, str | None]) -> LineOut:
    line, barcode, title, shelf = row
    return LineOut(copy_id=line.copy_id, outcome=line.outcome, barcode=barcode, book_title=title, shelf_location=shelf)


def _copy_of(db: Session, copy_id: int) -> Copy:
    copy = db.get(Copy, copy_id)
    assert copy is not None
    return copy


def _mark_missing_copies(db: Session, now: datetime.datetime, count: InventoryCount) -> int:
    """LIB-INV-18 step 1: the copies of the ``missing`` lines that are still on the shelf become missing."""
    copy_ids = db.scalars(
        sa.select(InventoryLine.copy_id)
        .where(InventoryLine.count_id == count.id, InventoryLine.outcome == rules.OUTCOME_MISSING)
        .order_by(InventoryLine.copy_id)
    ).all()
    marked = 0
    for copy_id in copy_ids:
        copy = _copy_of(db, copy_id)
        if _on_shelf_of(copy, count):
            mark_missing(db, now, copy)
            marked += 1
    return marked


def _restore_found_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    count: InventoryCount,
    scans: list[InventoryScan],
) -> int:
    """LIB-INV-18 step 2: lost or missing copies that were scanned are back at the branch."""
    found = 0
    for scan in scans:
        if scan.result == "found_lost" and scan.copy_id is not None:
            copy = _copy_of(db, scan.copy_id)
            if copy.status in ("lost", "missing"):
                restore_copy(db, now, actor.id, holidays, copy, count.branch_id)
                scan.applied = True
                found += 1
    return found


def _relocate_wrong_branch_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    count: InventoryCount,
    scans: list[InventoryScan],
) -> int:
    """LIB-INV-18 step 3: available copies scanned in the wrong branch move to the branch of the count."""
    relocated = 0
    for scan in scans:
        if scan.result == "wrong_branch" and scan.copy_id is not None:
            copy = _copy_of(db, scan.copy_id)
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
        raise Forbidden("Only an admin applies a count with more than 10 missing copies")
    if count.status != rules.STATUS_CLOSED:
        raise invalid_count_status(count, "applying")

    marked = _mark_missing_copies(db, now, count)
    scans = db.scalars(
        sa.select(InventoryScan)
        .where(InventoryScan.count_id == count.id, InventoryScan.result.in_(("found_lost", "wrong_branch")))
        .order_by(InventoryScan.id)
    ).all()
    found = _restore_found_copies(db, now, actor, holidays, count, scans)
    relocated = _relocate_wrong_branch_copies(db, now, actor, holidays, count, scans)

    count.status = rules.STATUS_APPLIED
    count.applied_at = now
    db.flush()
    emit_count_event(
        db, now, actor, "inventory_count_applied", count, missing_marked=marked, found=found, relocated=relocated
    )
    return marked, found, relocated
