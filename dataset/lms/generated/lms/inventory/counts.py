"""Starting, reading and cancelling counts, and scanning copies."""

from __future__ import annotations

import datetime
from collections import Counter
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.core.timeutil import format_datetime
from lms.inventory import rules
from lms.inventory.models import ExpectedCopy, InventoryCount, InventoryLine, InventoryScan
from lms.inventory.schemas import (
    CountDetailOut,
    CountOut,
    ProblemsOut,
    ProgressOut,
    ScanOut,
    SummaryOut,
)
from lms.staff.schedule import load_schedule


def _not_found(resource: str, label: str, resource_id: int) -> NotFound:
    return NotFound(f"{label} {resource_id} does not exist", details={"resource": resource, "id": resource_id})


def get_count_or_404(db: Session, count_id: int) -> InventoryCount:
    count = db.get(InventoryCount, count_id)
    if count is None:
        raise _not_found("inventory_count", "Inventory count", count_id)
    return count


def get_scan_or_404(db: Session, scan_id: int) -> InventoryScan:
    scan = db.get(InventoryScan, scan_id)
    if scan is None:
        raise _not_found("inventory_scan", "Inventory scan", scan_id)
    return scan


def invalid_count_status(count: InventoryCount, action: str) -> Conflict:
    return Conflict(
        f"Inventory count {count.id} has status {count.status}: {action} is not allowed",
        code="INVALID_COUNT_STATUS",
        details={"id": count.id, "status": count.status},
    )


def where_equals_if_set[S: sa.Select[Any]](stmt: S, column: Any, value: object | None) -> S:
    """Restrict ``stmt`` to the rows where ``column`` equals ``value``; do nothing when ``value`` is ``None``."""
    if value is None:
        return stmt
    return stmt.where(column == value)


# --- reading -------------------------------------------------------------------------------------


def _format_optional(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def expected_ids(db: Session, count_id: int) -> list[int]:
    return list(
        db.scalars(
            sa.select(ExpectedCopy.copy_id).where(ExpectedCopy.count_id == count_id).order_by(ExpectedCopy.copy_id)
        )
    )


def scanned_copy_ids(db: Session, count_id: int) -> set[int]:
    """The ids of the copies that have a scan in the count."""
    return set(
        db.scalars(
            sa.select(InventoryScan.copy_id).where(
                InventoryScan.count_id == count_id, InventoryScan.copy_id.is_not(None)
            )
        )
    )


def _base(count: InventoryCount, expected: list[int]) -> CountOut:
    return CountOut(
        id=count.id,
        branch_id=count.branch_id,
        name=count.name,
        shelf_prefix=count.shelf_prefix,
        status=count.status,
        cancel_reason=count.cancel_reason,
        started_at=format_datetime(count.started_at),
        closed_at=_format_optional(count.closed_at),
        applied_at=_format_optional(count.applied_at),
        expected=expected,
        expected_count=len(expected),
    )


def count_out(db: Session, count: InventoryCount) -> CountOut:
    return _base(count, expected_ids(db, count.id))


def outcome_counts(db: Session, count_id: int) -> Counter[str]:
    """The number of lines of the count for each outcome; an outcome without lines counts 0."""
    rows = db.execute(
        sa.select(InventoryLine.outcome, sa.func.count())
        .where(InventoryLine.count_id == count_id)
        .group_by(InventoryLine.outcome)
    ).all()
    return Counter(dict(rows))


def _summary_from(outcomes: Counter[str]) -> SummaryOut:
    found = outcomes[rules.OUTCOME_FOUND]
    missing = outcomes[rules.OUTCOME_MISSING]
    moved = outcomes[rules.OUTCOME_MOVED]
    return SummaryOut(
        expected=found + missing + moved,
        found=found,
        missing=missing,
        moved=moved,
        accuracy=rules.accuracy(found, missing),
    )


def summary_of(db: Session, count_id: int) -> SummaryOut | None:
    """The summary from the stored lines; ``None`` while the count has none."""
    outcomes = outcome_counts(db, count_id)
    if not outcomes:
        return None
    return _summary_from(outcomes)


def summary_of_lines(db: Session, count_id: int) -> SummaryOut:
    """The summary from the stored lines; all zero (and accuracy 100.0) when the count has none."""
    return _summary_from(outcome_counts(db, count_id))


def _result_counts(db: Session, count_id: int) -> Counter[str]:
    rows = db.execute(
        sa.select(InventoryScan.result, sa.func.count())
        .where(InventoryScan.count_id == count_id)
        .group_by(InventoryScan.result)
    ).all()
    return Counter(dict(rows))


def progress_of(db: Session, count_id: int, expected: int) -> ProgressOut:
    """How many of the ``expected`` copies were scanned, and how many scans had a problem result."""
    scanned_expected = (
        db.scalar(
            sa.select(sa.func.count(sa.distinct(InventoryScan.copy_id)))
            .join(
                ExpectedCopy,
                sa.and_(ExpectedCopy.count_id == InventoryScan.count_id, ExpectedCopy.copy_id == InventoryScan.copy_id),
            )
            .where(InventoryScan.count_id == count_id)
        )
        or 0
    )
    results = _result_counts(db, count_id)
    problems = ProblemsOut(**{name: results[name] for name in rules.PROBLEM_RESULTS})
    return ProgressOut(
        expected=expected, scanned_expected=scanned_expected, remaining=expected - scanned_expected, problems=problems
    )


def count_detail_out(db: Session, count: InventoryCount) -> CountDetailOut:
    expected = expected_ids(db, count.id)
    return CountDetailOut(
        **_base(count, expected).model_dump(),
        progress=progress_of(db, count.id, len(expected)),
        summary=summary_of(db, count.id),
    )


def scan_out(scan: InventoryScan) -> ScanOut:
    fields = {name: getattr(scan, name) for name in ScanOut.model_fields}
    fields["scanned_at"] = format_datetime(scan.scanned_at)
    return ScanOut(**fields)


def emit_count_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    count: InventoryCount,
    **extra: Any,
) -> None:
    """Write an audit entry about ``count``; the branch, name and prefix of the count are always in the details."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="inventory_count",
        entity_id=count.id,
        details={"branch_id": count.branch_id, "name": count.name, "shelf_prefix": count.shelf_prefix, **extra},
    )


_emit = emit_count_event


# --- starting ----------------------------------------------------------------------------------


def snapshot_of(db: Session, branch_id: int, prefix: str | None) -> list[int]:
    """The copies in the scope of a count that have a shelf status, ascending."""
    rows = db.execute(
        sa.select(Copy.id, Copy.shelf_location)
        .where(Copy.current_branch_id == branch_id, Copy.status.in_(rules.SHELF_STATUSES))
        .order_by(Copy.id)
    )
    return [copy_id for copy_id, shelf in rows if rules.in_prefix(shelf, prefix)]


def _require_open_branch(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], branch_id: int
) -> Branch:
    """The branch of a new count: it must exist (422), be active (409) and be open today (409)."""
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise ValidationFailed.single("branch_id", f"branch {branch_id} does not exist")
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": "branch_id", "id": branch.id}
        )
    day = now.date()
    reason = load_schedule(db, branch.id).closed_reason(day, holidays)
    if reason is not None:
        raise Conflict(
            "The branch is not open today",
            code="BRANCH_NOT_OPEN",
            details={"reason": reason.split(":")[0], "date": day.isoformat()},
        )
    return branch


def _require_no_overlap(db: Session, branch: Branch, prefix: str | None) -> None:
    open_counts = db.scalars(
        sa.select(InventoryCount)
        .where(InventoryCount.branch_id == branch.id, InventoryCount.status == rules.COUNT_OPEN)
        .order_by(InventoryCount.id)
    )
    for other in open_counts:
        if rules.prefixes_overlap(other.shelf_prefix, prefix):
            raise Conflict(
                f"The open count {other.id} of the branch overlaps",
                code="COUNT_SCOPE_OVERLAP",
                details={"count_id": other.id},
            )


def _snapshot_or_raise(db: Session, branch: Branch, prefix: str | None) -> list[int]:
    expected = snapshot_of(db, branch.id, prefix)
    if not expected:
        raise Conflict("The count has no copies to count", code="COUNT_EMPTY", details={"branch_id": branch.id})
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
    """Start a count of a branch: check the branch and the scope, then take the snapshot of the copies."""
    branch = _require_open_branch(db, now, holidays, branch_id)
    _require_no_overlap(db, branch, shelf_prefix)
    expected = _snapshot_or_raise(db, branch, shelf_prefix)

    count = InventoryCount(
        branch_id=branch.id, name=name, shelf_prefix=shelf_prefix, status=rules.COUNT_OPEN, started_at=now
    )
    db.add(count)
    db.flush()
    db.add_all(ExpectedCopy(count_id=count.id, copy_id=copy_id) for copy_id in expected)
    db.flush()
    emit_count_event(db, now, actor, "inventory_count_started", count, expected_count=len(expected))
    return count


def list_stmt(*, branch_id: int | None = None, status: str | None = None) -> sa.Select[tuple[InventoryCount]]:
    """The counts, newest first, optionally of one branch or one status."""
    stmt = sa.select(InventoryCount).order_by(InventoryCount.id.desc())
    stmt = where_equals_if_set(stmt, InventoryCount.branch_id, branch_id)
    return where_equals_if_set(stmt, InventoryCount.status, status)


def cancel_count(db: Session, now: datetime.datetime, actor: User, count: InventoryCount) -> InventoryCount:
    """Cancel an open or closed count at the request of staff."""
    if count.status not in rules.CANCELLABLE_STATUSES:
        raise invalid_count_status(count, "cancellation")
    count.cancel(rules.CANCEL_STAFF_REQUEST)
    emit_count_event(db, now, actor, "inventory_count_cancelled", count, cancel_reason=rules.CANCEL_STAFF_REQUEST)
    return count


# --- scanning ------------------------------------------------------------------------------------


def normalize_barcode(raw: str) -> str:
    """The stored form of a scanned barcode."""
    return raw.upper()


def scan_result(copy: Copy | None, count: InventoryCount, expected: set[int], scanned: set[int]) -> str:
    """The result of a scan: the first rule that applies."""
    if copy is None:
        return rules.RESULT_UNKNOWN
    if copy.id in scanned:
        return rules.RESULT_DUPLICATE
    if copy.id in expected:
        return rules.RESULT_EXPECTED
    if copy.status in rules.LOST_STATUSES:
        return rules.RESULT_FOUND_LOST
    if copy.status == rules.COPY_WITHDRAWN:
        return rules.RESULT_WITHDRAWN
    if copy.current_branch_id is None or copy.current_branch_id != count.branch_id:
        return rules.RESULT_WRONG_BRANCH
    if copy.status not in rules.SHELF_STATUSES:
        return rules.RESULT_UNEXPECTED_STATUS
    return rules.RESULT_OUT_OF_SCOPE


def _copies_by_barcode(db: Session, barcodes: list[str]) -> dict[str, Copy]:
    return {copy.barcode: copy for copy in db.scalars(sa.select(Copy).where(Copy.barcode.in_(sorted(set(barcodes)))))}


def add_scans(
    db: Session, now: datetime.datetime, actor: User, count: InventoryCount, barcodes: list[str]
) -> list[InventoryScan]:
    """Scan the barcodes, in the order of the request, into an open count."""
    if not count.is_open:
        raise invalid_count_status(count, "scanning")
    expected = set(expected_ids(db, count.id))
    scanned = scanned_copy_ids(db, count.id)
    normalized = [normalize_barcode(raw) for raw in barcodes]
    copies = _copies_by_barcode(db, normalized)
    scans: list[InventoryScan] = []
    for barcode in normalized:
        copy = copies.get(barcode)
        scan = InventoryScan(
            count_id=count.id,
            barcode=barcode,
            copy_id=copy.id if copy is not None else None,
            result=scan_result(copy, count, expected, scanned),
            scanned_at=now,
            scanned_by=actor.id,
        )
        db.add(scan)
        if copy is not None:
            scanned.add(copy.id)
        scans.append(scan)
    db.flush()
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
    """The scans of a count in the order they were made, optionally with one result."""
    stmt = sa.select(InventoryScan).where(InventoryScan.count_id == count_id).order_by(InventoryScan.id)
    return where_equals_if_set(stmt, InventoryScan.result, result)


def _emit_scan_removed(
    db: Session, now: datetime.datetime, actor: User, scan_id: int, details: dict[str, Any]
) -> None:
    record(
        db,
        at=now,
        event="inventory_scan_removed",
        actor_user_id=actor.id,
        entity_type="inventory_scan",
        entity_id=scan_id,
        details=details,
    )


def remove_scan(db: Session, now: datetime.datetime, actor: User, scan: InventoryScan) -> None:
    """Remove a scan of an open count; later ``duplicate`` scans keep their result, and the copy counts as scanned
    while a scan of it is left."""
    count = get_count_or_404(db, scan.count_id)
    if not count.is_open:
        raise invalid_count_status(count, "removing a scan")
    details = {"count_id": count.id, "barcode": scan.barcode, "copy_id": scan.copy_id, "result": scan.result}
    scan_id = scan.id
    db.delete(scan)
    db.flush()
    _emit_scan_removed(db, now, actor, scan_id, details)
