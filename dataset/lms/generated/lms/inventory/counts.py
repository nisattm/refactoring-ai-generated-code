"""Starting, reading and cancelling counts, scanning (LIB-INV-01 to LIB-INV-13, LIB-INV-29)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.core.errors import Conflict, ValidationFailed
from lms.core.timeutil import format_datetime
from lms.inventory import rules
from lms.inventory.common import audit, emit_count_event, format_optional, get_or_404
from lms.inventory.models import (
    COUNT_CANCELLED,
    COUNT_CLOSED,
    COUNT_OPEN,
    OUTCOME_FOUND,
    OUTCOME_MISSING,
    OUTCOME_MOVED,
    SCAN_DUPLICATE,
    SCAN_EXPECTED,
    SCAN_FOUND_LOST,
    SCAN_OUT_OF_SCOPE,
    SCAN_UNEXPECTED_STATUS,
    SCAN_UNKNOWN,
    SCAN_WITHDRAWN,
    SCAN_WRONG_BRANCH,
    ExpectedCopy,
    InventoryCount,
    InventoryLine,
    InventoryScan,
)
from lms.inventory.schemas import (
    CountDetailOut,
    CountOut,
    ProblemsOut,
    ProgressOut,
    ScanOut,
    SummaryOut,
)
from lms.staff.schedule import load_schedule


def get_count_or_404(db: Session, count_id: int) -> InventoryCount:
    return get_or_404(db, InventoryCount, count_id, "Inventory count", "inventory_count")


def get_scan_or_404(db: Session, scan_id: int) -> InventoryScan:
    return get_or_404(db, InventoryScan, scan_id, "Inventory scan", "inventory_scan")


def invalid_count_status(count: InventoryCount, action: str) -> Conflict:
    return Conflict(
        f"Inventory count {count.id} has status {count.status}: {action} is not allowed",
        code="INVALID_COUNT_STATUS",
        details={"id": count.id, "status": count.status},
    )


def expected_ids(db: Session, count_id: int) -> list[int]:
    return list(
        db.scalars(
            sa.select(ExpectedCopy.copy_id).where(ExpectedCopy.count_id == count_id).order_by(ExpectedCopy.copy_id)
        )
    )


def scanned_copy_ids(db: Session, count_id: int) -> set[int]:
    """The ids of the copies with a scan in the count."""
    return set(
        db.scalars(
            sa.select(InventoryScan.copy_id).where(
                InventoryScan.count_id == count_id, InventoryScan.copy_id.is_not(None)
            )
        )
    )


def _count_fields(count: InventoryCount, expected: list[int]) -> dict[str, Any]:
    return {
        "id": count.id,
        "branch_id": count.branch_id,
        "name": count.name,
        "shelf_prefix": count.shelf_prefix,
        "status": count.status,
        "cancel_reason": count.cancel_reason,
        "started_at": format_datetime(count.started_at),
        "closed_at": format_optional(count.closed_at),
        "applied_at": format_optional(count.applied_at),
        "expected": expected,
        "expected_count": len(expected),
    }


def count_out(db: Session, count: InventoryCount) -> CountOut:
    expected = expected_ids(db, count.id)
    return CountOut(**_count_fields(count, expected))


def summary_of(db: Session, count_id: int) -> SummaryOut | None:
    """LIB-INV-15 from the stored lines; ``None`` while the count has none."""
    rows = dict(
        db.execute(
            sa.select(InventoryLine.outcome, sa.func.count())
            .where(InventoryLine.count_id == count_id)
            .group_by(InventoryLine.outcome)
        ).all()
    )
    if not rows:
        return None
    found = rows.get(OUTCOME_FOUND, 0)
    missing = rows.get(OUTCOME_MISSING, 0)
    moved = rows.get(OUTCOME_MOVED, 0)
    return SummaryOut(
        expected=found + missing + moved,
        found=found,
        missing=missing,
        moved=moved,
        accuracy=rules.accuracy(found, missing),
    )


def progress_of(db: Session, count: InventoryCount, expected: int) -> ProgressOut:
    """LIB-INV-05."""
    scanned_expected = (
        db.scalar(
            sa.select(sa.func.count(sa.distinct(InventoryScan.copy_id)))
            .join(
                ExpectedCopy,
                sa.and_(ExpectedCopy.count_id == InventoryScan.count_id, ExpectedCopy.copy_id == InventoryScan.copy_id),
            )
            .where(InventoryScan.count_id == count.id)
        )
        or 0
    )
    counts = dict(
        db.execute(
            sa.select(InventoryScan.result, sa.func.count())
            .where(InventoryScan.count_id == count.id)
            .group_by(InventoryScan.result)
        ).all()
    )
    problems = ProblemsOut(**{name: counts.get(name, 0) for name in rules.PROBLEM_RESULTS})
    return ProgressOut(
        expected=expected, scanned_expected=scanned_expected, remaining=expected - scanned_expected, problems=problems
    )


def count_detail_out(db: Session, count: InventoryCount) -> CountDetailOut:
    expected = expected_ids(db, count.id)
    return CountDetailOut(
        **_count_fields(count, expected),
        progress=progress_of(db, count, len(expected)),
        summary=summary_of(db, count.id),
    )


def scan_out(scan: InventoryScan) -> ScanOut:
    return ScanOut(
        id=scan.id,
        count_id=scan.count_id,
        barcode=scan.barcode,
        copy_id=scan.copy_id,
        result=scan.result,
        scanned_at=format_datetime(scan.scanned_at),
        scanned_by=scan.scanned_by,
    )


# --- starting ----------------------------------------------------------------------------------


def snapshot_of(db: Session, branch_id: int, prefix: str | None) -> list[int]:
    """LIB-INV-02: the copies in the scope of a count that have a shelf status, ascending."""
    rows = db.execute(
        sa.select(Copy.id, Copy.shelf_location)
        .where(Copy.current_branch_id == branch_id, Copy.status.in_(rules.SHELF_STATUSES))
        .order_by(Copy.id)
    )
    return [copy_id for copy_id, shelf in rows if rules.in_prefix(shelf, prefix)]


def _check_branch_open(db: Session, branch: Branch, day: datetime.date, holidays: Container[datetime.date]) -> None:
    """The branch must be active and open on ``day``."""
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": "branch_id", "id": branch.id}
        )
    reason = load_schedule(db, branch.id).closed_reason(day, holidays)
    if reason is not None:
        raise Conflict(
            "The branch is not open today",
            code="BRANCH_NOT_OPEN",
            details={"reason": reason.split(":")[0], "date": day.isoformat()},
        )


def _check_scope(db: Session, branch_id: int, shelf_prefix: str | None) -> list[int]:
    """The snapshot of the scope; no open count of the branch overlaps and it is not empty."""
    open_counts = db.scalars(
        sa.select(InventoryCount)
        .where(InventoryCount.branch_id == branch_id, InventoryCount.status == COUNT_OPEN)
        .order_by(InventoryCount.id)
    )
    for other in open_counts:
        if rules.prefixes_overlap(other.shelf_prefix, shelf_prefix):
            raise Conflict(
                f"The open count {other.id} of the branch overlaps",
                code="COUNT_SCOPE_OVERLAP",
                details={"count_id": other.id},
            )
    expected = snapshot_of(db, branch_id, shelf_prefix)
    if not expected:
        raise Conflict("The count has no copies to count", code="COUNT_EMPTY", details={"branch_id": branch_id})
    return expected


def start_count(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    *,
    branch_id: int,
    name: str,
    shelf_prefix: str | None,
) -> InventoryCount:
    """LIB-INV-01 to LIB-INV-03, LIB-INV-29."""
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise ValidationFailed.single("branch_id", f"branch {branch_id} does not exist")
    _check_branch_open(db, branch, now.date(), holidays)
    expected = _check_scope(db, branch.id, shelf_prefix)

    count = InventoryCount(branch_id=branch.id, name=name, shelf_prefix=shelf_prefix, status=COUNT_OPEN, started_at=now)
    db.add(count)
    db.flush()
    db.add_all(ExpectedCopy(count_id=count.id, copy_id=copy_id) for copy_id in expected)
    db.flush()
    emit_count_event(db, now, actor, "inventory_count_started", count, expected_count=len(expected))
    return count


def list_stmt(*, branch_id: int | None = None, status: str | None = None) -> sa.Select[tuple[InventoryCount]]:
    """LIB-INV-05."""
    conditions: list[sa.ColumnElement[bool]] = []
    if branch_id is not None:
        conditions.append(InventoryCount.branch_id == branch_id)
    if status is not None:
        conditions.append(InventoryCount.status == status)
    return sa.select(InventoryCount).where(*conditions).order_by(InventoryCount.id.desc())


def cancel_count(db: Session, now: datetime.datetime, actor: User, count: InventoryCount) -> InventoryCount:
    """LIB-INV-06."""
    if count.status not in (COUNT_OPEN, COUNT_CLOSED):
        raise invalid_count_status(count, "cancellation")
    count.status = COUNT_CANCELLED
    count.cancel_reason = "staff_request"
    emit_count_event(db, now, actor, "inventory_count_cancelled", count, cancel_reason="staff_request")
    return count


# --- scanning ------------------------------------------------------------------------------------


def scan_result(copy: Copy | None, count: InventoryCount, expected: set[int], scanned: set[int]) -> str:
    """LIB-INV-08: the first rule that applies."""
    if copy is None:
        return SCAN_UNKNOWN
    if copy.id in scanned:
        return SCAN_DUPLICATE
    if copy.id in expected:
        return SCAN_EXPECTED
    if copy.status in rules.FOUND_ELIGIBLE_STATUSES:
        return SCAN_FOUND_LOST
    if copy.status == "withdrawn":
        return SCAN_WITHDRAWN
    if copy.current_branch_id is None or copy.current_branch_id != count.branch_id:
        return SCAN_WRONG_BRANCH
    if copy.status not in rules.SHELF_STATUSES:
        return SCAN_UNEXPECTED_STATUS
    return SCAN_OUT_OF_SCOPE


def add_scans(
    db: Session, now: datetime.datetime, actor: User, count: InventoryCount, barcodes: list[str]
) -> list[InventoryScan]:
    """LIB-INV-07."""
    if count.status != COUNT_OPEN:
        raise invalid_count_status(count, "scanning")
    expected = set(expected_ids(db, count.id))
    scanned = scanned_copy_ids(db, count.id)
    normalized = [raw.upper() for raw in barcodes]
    copies_by_barcode: dict[str, Copy] = {}
    if normalized:
        copies_by_barcode = {c.barcode: c for c in db.scalars(sa.select(Copy).where(Copy.barcode.in_(normalized)))}
    scans: list[InventoryScan] = []
    for barcode in normalized:
        copy = copies_by_barcode.get(barcode)
        result = scan_result(copy, count, expected, scanned)
        scan = InventoryScan(
            count_id=count.id,
            barcode=barcode,
            copy_id=copy.id if copy is not None else None,
            result=result,
            scanned_at=now,
            scanned_by=actor.id,
        )
        db.add(scan)
        db.flush()
        if copy is not None:
            scanned.add(copy.id)
        scans.append(scan)
    emit_count_event(
        db,
        now,
        actor,
        "inventory_scans_added",
        count,
        scan_ids=[s.id for s in scans],
        barcodes=[s.barcode for s in scans],
        results=[s.result for s in scans],
    )
    return scans


def scan_list_stmt(count_id: int, result: str | None) -> sa.Select[tuple[InventoryScan]]:
    """LIB-INV-11."""
    conditions: list[sa.ColumnElement[bool]] = [InventoryScan.count_id == count_id]
    if result is not None:
        conditions.append(InventoryScan.result == result)
    return sa.select(InventoryScan).where(*conditions).order_by(InventoryScan.id)


def remove_scan(db: Session, now: datetime.datetime, actor: User, scan: InventoryScan) -> None:
    """LIB-INV-12: later ``duplicate`` scans keep their result; the copy counts as scanned while a scan is left."""
    count = db.get(InventoryCount, scan.count_id)
    assert count is not None
    if count.status != COUNT_OPEN:
        raise invalid_count_status(count, "removing a scan")
    details = {"count_id": count.id, "barcode": scan.barcode, "copy_id": scan.copy_id, "result": scan.result}
    scan_id = scan.id
    db.delete(scan)
    db.flush()
    audit(db, now, actor.id, "inventory_scan_removed", "inventory_scan", scan_id, details)
