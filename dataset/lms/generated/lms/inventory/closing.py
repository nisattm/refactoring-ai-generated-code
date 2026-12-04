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
from lms.inventory.audit_log import emit_count_event
from lms.inventory.counts import expected_ids, invalid_count_status, scanned_copy_ids, summary_of
from lms.inventory.missing import mark_missing, restore_copy
from lms.inventory.models import InventoryCount, InventoryLine, InventoryScan
from lms.inventory.schemas import LineOut, SummaryOut


def _outcome_of(copy: Copy, count: InventoryCount, scanned: set[int]) -> str:
    """LIB-INV-14: the outcome of an expected copy when the count is closed."""
    if copy.id in scanned:
        return rules.OUTCOME_FOUND
    if _is_on_shelf_of(copy, count):
        return rules.OUTCOME_MISSING
    return rules.OUTCOME_MOVED


def _is_on_shelf_of(copy: Copy, count: InventoryCount) -> bool:
    return copy.status in rules.SHELF_STATUSES and copy.current_branch_id == count.branch_id


def close_count(db: Session, now: datetime.datetime, actor: User, count: InventoryCount) -> SummaryOut:
    """LIB-INV-14, LIB-INV-15."""
    if count.status != rules.COUNT_OPEN:
        raise invalid_count_status(count, "closing")
    scanned = scanned_copy_ids(db, count.id)
    expected = expected_ids(db, count.id)
    copies = {c.id: c for c in db.scalars(sa.select(Copy).where(Copy.id.in_(expected)))} if expected else {}
    db.add_all(
        InventoryLine(count_id=count.id, copy_id=copy_id, outcome=_outcome_of(copies[copy_id], count, scanned))
        for copy_id in expected
    )
    count.status = rules.COUNT_CLOSED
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


def _missing_line_copy_ids(db: Session, count_id: int) -> list[int]:
    return list(
        db.scalars(
            sa.select(InventoryLine.copy_id)
            .where(InventoryLine.count_id == count_id, InventoryLine.outcome == rules.OUTCOME_MISSING)
            .order_by(InventoryLine.copy_id)
        )
    )


def _get_copy(db: Session, copy_id: int) -> Copy:
    copy = db.get(Copy, copy_id)
    assert copy is not None
    return copy


def _scans_with_copy(db: Session, count_id: int, result: str) -> list[tuple[InventoryScan, Copy]]:
    """The scans of a count with the given result and a known copy, in scan order."""
    scans = db.scalars(
        sa.select(InventoryScan)
        .where(InventoryScan.count_id == count_id, InventoryScan.result == result)
        .order_by(InventoryScan.id)
    ).all()
    return [(scan, _get_copy(db, scan.copy_id)) for scan in scans if scan.copy_id is not None]


def _mark_missing_lines(db: Session, now: datetime.datetime, count: InventoryCount, copy_ids: list[int]) -> int:
    """LIB-INV-18 step 1."""
    marked = 0
    for copy_id in copy_ids:
        copy = _get_copy(db, copy_id)
        if _is_on_shelf_of(copy, count):
            mark_missing(db, now, copy)
            marked += 1
    return marked


def _restore_found_lost(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    count: InventoryCount,
) -> int:
    """LIB-INV-18 step 2."""
    found = 0
    for scan, copy in _scans_with_copy(db, count.id, "found_lost"):
        if copy.status in rules.UNSHELVED_STATUSES:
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
) -> int:
    """LIB-INV-18 step 3."""
    relocated = 0
    for scan, copy in _scans_with_copy(db, count.id, "wrong_branch"):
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
    missing_ids = _missing_line_copy_ids(db, count.id)
    if len(missing_ids) > rules.APPLY_ADMIN_LIMIT and actor.role != "admin":
        raise Forbidden("Only an admin applies a count with more than 10 missing copies")
    if count.status != rules.COUNT_CLOSED:
        raise invalid_count_status(count, "applying")

    marked = _mark_missing_lines(db, now, count, missing_ids)
    found = _restore_found_lost(db, now, actor, holidays, count)
    relocated = _relocate_wrong_branch(db, now, actor, holidays, count)

    count.status = rules.COUNT_APPLIED
    count.applied_at = now
    db.flush()
    emit_count_event(
        db, now, actor, "inventory_count_applied", count, missing_marked=marked, found=found, relocated=relocated
    )
    return marked, found, relocated
