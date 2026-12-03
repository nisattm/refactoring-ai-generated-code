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
from lms.inventory.counts import emit_count_event, expected_ids, invalid_count_status, scanned_copy_ids, summary_of
from lms.inventory.missing import mark_missing, restore_copy
from lms.inventory.models import InventoryCount, InventoryLine, InventoryScan
from lms.inventory.schemas import LineOut, SummaryOut


def _line_outcome(copy: Copy, count: InventoryCount, scanned: set[int]) -> str:
    """LIB-INV-14: the outcome of one expected copy."""
    if copy.id in scanned:
        return rules.FOUND
    if rules.is_shelved_at(copy, count.branch_id):
        return rules.MISSING
    return rules.MOVED


def close_count(db: Session, now: datetime.datetime, actor: User, count: InventoryCount) -> SummaryOut:
    """LIB-INV-14, LIB-INV-15."""
    if count.status != rules.OPEN:
        raise invalid_count_status(count, "closing")
    scanned = scanned_copy_ids(db, count.id)
    expected = expected_ids(db, count.id)
    copies = {c.id: c for c in db.scalars(sa.select(Copy).where(Copy.id.in_(expected)))} if expected else {}
    for copy_id in expected:
        outcome = _line_outcome(copies[copy_id], count, scanned)
        db.add(InventoryLine(count_id=count.id, copy_id=copy_id, outcome=outcome))
    count.status = rules.CLOSED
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


def _missing_line_copy_ids(db: Session, count_id: int) -> Sequence[int]:
    return db.scalars(
        sa.select(InventoryLine.copy_id)
        .where(InventoryLine.count_id == count_id, InventoryLine.outcome == rules.MISSING)
        .order_by(InventoryLine.copy_id)
    ).all()


def missing_line_count(db: Session, count_id: int) -> int:
    return (
        db.scalar(
            sa.select(sa.func.count())
            .select_from(InventoryLine)
            .where(InventoryLine.count_id == count_id, InventoryLine.outcome == rules.MISSING)
        )
        or 0
    )


def _copy_of(db: Session, copy_id: int) -> Copy:
    copy = db.get(Copy, copy_id)
    assert copy is not None
    return copy


def _mark_missing_lines(db: Session, now: datetime.datetime, count: InventoryCount) -> int:
    """LIB-INV-18 step 1: the copies of the ``missing`` lines that are still on the shelf become ``missing``."""
    marked = 0
    for copy_id in _missing_line_copy_ids(db, count.id):
        copy = _copy_of(db, copy_id)
        if rules.is_shelved_at(copy, count.branch_id):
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
    """LIB-INV-18 step 2: scanned ``lost`` or ``missing`` copies are back at the branch of the count."""
    found = 0
    for scan in scans:
        if scan.result != "found_lost" or scan.copy_id is None:
            continue
        copy = _copy_of(db, scan.copy_id)
        if copy.status in rules.UNACCOUNTED_STATUSES:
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
    """LIB-INV-18 step 3: scanned available copies of another branch move to the branch of the count."""
    relocated = 0
    for scan in scans:
        if scan.result != "wrong_branch" or scan.copy_id is None:
            continue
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
    if count.status != rules.CLOSED:
        raise invalid_count_status(count, "applying")

    marked = _mark_missing_lines(db, now, count)
    scans = db.scalars(
        sa.select(InventoryScan)
        .where(InventoryScan.count_id == count.id, InventoryScan.result.in_(("found_lost", "wrong_branch")))
        .order_by(InventoryScan.id)
    ).all()
    found = _restore_found_lost(db, now, actor, holidays, count, scans)
    relocated = _relocate_wrong_branch(db, now, actor, holidays, count, scans)

    count.status = rules.APPLIED
    count.applied_at = now
    db.flush()
    emit_count_event(
        db, now, actor, "inventory_count_applied", count, missing_marked=marked, found=found, relocated=relocated
    )
    return marked, found, relocated
