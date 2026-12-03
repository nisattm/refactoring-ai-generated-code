"""Closing and applying a count, reading lines."""

from __future__ import annotations

import datetime
from collections.abc import Container, Iterable
from typing import NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.catalog.models import Book, Copy
from lms.catalog.release import release_copy
from lms.core.errors import Forbidden
from lms.inventory import rules
from lms.inventory.counts import (
    emit_count_event,
    expected_ids,
    invalid_count_status,
    outcome_counts,
    scanned_copy_ids,
    summary_of_lines,
    where_if_set,
)
from lms.inventory.missing import mark_missing, restore_copy
from lms.inventory.models import InventoryCount, InventoryLine, InventoryScan
from lms.inventory.schemas import LineOut, SummaryOut


class ApplyResult(NamedTuple):
    """What applying a count changed; it unpacks as ``(missing_marked, found, relocated)``."""

    missing_marked: int
    found: int
    relocated: int


class LineRow(NamedTuple):
    """A row of ``line_list_stmt``."""

    line: InventoryLine
    barcode: str
    book_title: str
    shelf_location: str | None


def _is_on_shelf_at(copy: Copy, branch_id: int) -> bool:
    return copy.status in rules.SHELF_STATUSES and copy.current_branch_id == branch_id


def _outcome_of(copy: Copy, count: InventoryCount, scanned: set[int]) -> str:
    """The outcome of an expected copy: scanned, still on its shelf, or somewhere else now."""
    if copy.id in scanned:
        return rules.OUTCOME_FOUND
    if _is_on_shelf_at(copy, count.branch_id):
        return rules.OUTCOME_MISSING
    return rules.OUTCOME_MOVED


def _copies_by_id(db: Session, copy_ids: Iterable[int]) -> dict[int, Copy]:
    ids = set(copy_ids)
    if not ids:
        return {}
    return {copy.id: copy for copy in db.scalars(sa.select(Copy).where(Copy.id.in_(ids)))}


def _scans_with_copy(scans: list[InventoryScan], result: str) -> list[tuple[InventoryScan, int]]:
    """The scans with this result that are of a known copy, with the id of the copy."""
    return [(scan, scan.copy_id) for scan in scans if scan.result == result and scan.copy_id is not None]


def close_count(db: Session, now: datetime.datetime, actor: User, count: InventoryCount) -> SummaryOut:
    """Close an open count: store one line for each expected copy and return the summary."""
    if not count.is_open:
        raise invalid_count_status(count, "closing")
    scanned = scanned_copy_ids(db, count.id)
    expected = expected_ids(db, count.id)
    copies = _copies_by_id(db, expected)
    for copy_id in expected:
        outcome = _outcome_of(copies[copy_id], count, scanned)
        db.add(InventoryLine(count_id=count.id, copy_id=copy_id, outcome=outcome))
    count.status = rules.COUNT_CLOSED
    count.closed_at = now
    db.flush()
    summary = summary_of_lines(db, count.id)
    emit_count_event(db, now, actor, "inventory_count_closed", count, **summary.model_dump())
    return summary


def line_list_stmt(count_id: int, outcome: str | None) -> sa.Select[tuple[InventoryLine, str, str, str | None]]:
    """The lines of a count with the copy and the title, ordered by copy, optionally with one outcome."""
    stmt = (
        sa.select(InventoryLine, Copy.barcode, Book.title, Copy.shelf_location)
        .join(Copy, Copy.id == InventoryLine.copy_id)
        .join(Book, Book.id == Copy.book_id)
        .where(InventoryLine.count_id == count_id)
        .order_by(InventoryLine.copy_id)
    )
    return where_if_set(stmt, InventoryLine.outcome, outcome)


def line_out(row: tuple[InventoryLine, str, str, str | None]) -> LineOut:
    line_row = LineRow(*row)
    return LineOut(
        copy_id=line_row.line.copy_id,
        outcome=line_row.line.outcome,
        barcode=line_row.barcode,
        book_title=line_row.book_title,
        shelf_location=line_row.shelf_location,
    )


def missing_line_count(db: Session, count_id: int) -> int:
    return outcome_counts(db, count_id)[rules.OUTCOME_MISSING]


def _mark_missing_lines(db: Session, now: datetime.datetime, count: InventoryCount) -> int:
    """Mark the copies of the missing lines that are still on a shelf of the branch; return how many."""
    copy_ids = db.scalars(
        sa.select(InventoryLine.copy_id)
        .where(InventoryLine.count_id == count.id, InventoryLine.outcome == rules.OUTCOME_MISSING)
        .order_by(InventoryLine.copy_id)
    ).all()
    copies = _copies_by_id(db, copy_ids)
    marked = 0
    for copy_id in copy_ids:
        copy = copies[copy_id]
        if _is_on_shelf_at(copy, count.branch_id):
            mark_missing(db, now, copy)
            marked += 1
    return marked


def _restore_found_scans(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    count: InventoryCount,
    scans: list[InventoryScan],
) -> int:
    """Restore the lost or missing copies that were found in the count; return how many."""
    found_scans = _scans_with_copy(scans, rules.RESULT_FOUND_LOST)
    copies = _copies_by_id(db, (copy_id for _, copy_id in found_scans))
    restored = 0
    for scan, copy_id in found_scans:
        copy = copies[copy_id]
        if copy.status in rules.LOST_STATUSES:
            restore_copy(db, now, actor.id, holidays, copy, count.branch_id)
            scan.applied = True
            restored += 1
    return restored


def _relocate_wrong_branch_scans(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    count: InventoryCount,
    scans: list[InventoryScan],
) -> int:
    """Move the available copies found in another branch to the branch of the count; return how many."""
    wrong_scans = _scans_with_copy(scans, rules.RESULT_WRONG_BRANCH)
    copies = _copies_by_id(db, (copy_id for _, copy_id in wrong_scans))
    relocated = 0
    for scan, copy_id in wrong_scans:
        copy = copies[copy_id]
        if copy.status == rules.COPY_AVAILABLE and copy.current_branch_id != count.branch_id:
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
) -> ApplyResult:
    """Apply a closed count: mark the missing copies, restore the found lost copies, relocate the others."""
    if rules.apply_needs_admin(missing_line_count(db, count.id), actor.role):
        raise Forbidden(f"Only an admin applies a count with more than {rules.APPLY_ADMIN_LIMIT} missing copies")
    if count.status != rules.COUNT_CLOSED:
        raise invalid_count_status(count, "applying")

    marked = _mark_missing_lines(db, now, count)
    scans = list(
        db.scalars(
            sa.select(InventoryScan)
            .where(InventoryScan.count_id == count.id, InventoryScan.result.in_(rules.APPLIED_SCAN_RESULTS))
            .order_by(InventoryScan.id)
        )
    )
    found = _restore_found_scans(db, now, actor, holidays, count, scans)
    relocated = _relocate_wrong_branch_scans(db, now, actor, holidays, count, scans)

    count.status = rules.COUNT_APPLIED
    count.applied_at = now
    db.flush()
    result = ApplyResult(marked, found, relocated)
    emit_count_event(db, now, actor, "inventory_count_applied", count, **result._asdict())
    return result
