"""Inventory report (LIB-INV-32)."""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Collection

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.models import AuditEntry
from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.inventory import rules
from lms.inventory.models import (
    COUNT_APPLIED,
    OUTCOME_FOUND,
    OUTCOME_MISSING,
    OUTCOME_MOVED,
    SCAN_FOUND_LOST,
    InventoryCount,
    InventoryLine,
    InventoryScan,
)
from lms.inventory.schemas import InventoryReportRowOut


def _applied_counts(db: Session, first: datetime.datetime, after: datetime.datetime) -> list[InventoryCount]:
    """The counts applied in ``[first, after)``."""
    return list(
        db.scalars(
            sa.select(InventoryCount)
            .where(
                InventoryCount.status == COUNT_APPLIED,
                InventoryCount.applied_at >= first,
                InventoryCount.applied_at < after,
            )
            .order_by(InventoryCount.id)
        ).all()
    )


def _outcome_totals(db: Session, counts: Collection[InventoryCount]) -> dict[int, dict[str, int]]:
    """The number of lines by outcome of each count."""
    outcomes: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for count_id, outcome, n in db.execute(
        sa.select(InventoryLine.count_id, InventoryLine.outcome, sa.func.count())
        .where(InventoryLine.count_id.in_([c.id for c in counts]))
        .group_by(InventoryLine.count_id, InventoryLine.outcome)
    ):
        outcomes[count_id][outcome] = n
    return outcomes


def _found_event_counts(
    db: Session, first: datetime.datetime, after: datetime.datetime, branch_ids: Collection[int]
) -> dict[int, int]:
    """The ``copy_found`` events in ``[first, after)`` by branch."""
    found_events: dict[int, int] = defaultdict(int)
    for (details,) in db.execute(
        sa.select(AuditEntry.details).where(
            AuditEntry.event == "copy_found", AuditEntry.at >= first, AuditEntry.at < after
        )
    ):
        branch_id = details.get("branch_id") if isinstance(details, dict) else None
        if branch_id in branch_ids:
            found_events[branch_id] += 1
    return found_events


def _missing_now_by_branch(db: Session, branch_ids: Collection[int]) -> dict[int, int]:
    """The number of ``missing`` copies at each branch."""
    return dict(
        db.execute(
            sa.select(Copy.current_branch_id, sa.func.count())
            .where(Copy.current_branch_id.in_(branch_ids), Copy.status == "missing")
            .group_by(Copy.current_branch_id)
        ).all()
    )


def _applied_scans_by_branch(db: Session, counts: Collection[InventoryCount]) -> dict[int, int]:
    """The applied ``found_lost`` scans of the counts by branch."""
    return dict(
        db.execute(
            sa.select(InventoryCount.branch_id, sa.func.count())
            .select_from(InventoryScan)
            .join(InventoryCount, InventoryCount.id == InventoryScan.count_id)
            .where(
                InventoryScan.count_id.in_([c.id for c in counts]),
                InventoryScan.result == SCAN_FOUND_LOST,
                InventoryScan.applied.is_(True),
            )
            .group_by(InventoryCount.branch_id)
        ).all()
    )


def _row(
    branch_id: int,
    branch_counts: list[InventoryCount],
    outcomes: dict[int, dict[str, int]],
    missing_now: int,
    found_again: int,
) -> InventoryReportRowOut:
    ids = [c.id for c in branch_counts]
    found = sum(outcomes[i][OUTCOME_FOUND] for i in ids)
    missing = sum(outcomes[i][OUTCOME_MISSING] for i in ids)
    moved = sum(outcomes[i][OUTCOME_MOVED] for i in ids)
    last = max(c.applied_at for c in branch_counts if c.applied_at is not None)
    return InventoryReportRowOut(
        branch_id=branch_id,
        counts_applied=len(branch_counts),
        last_applied_on=last.date().isoformat(),
        expected=found + missing + moved,
        found=found,
        missing=missing,
        accuracy=rules.accuracy(found, missing),
        missing_now=missing_now,
        found_again=found_again,
    )


def inventory_report(db: Session, year: int) -> list[InventoryReportRowOut]:
    """One row per branch with a count applied in ``year``, ordered by branch code."""
    first, after = rules.year_bounds(year)
    counts = _applied_counts(db, first, after)
    if not counts:
        return []
    by_branch: dict[int, list[InventoryCount]] = defaultdict(list)
    for count in counts:
        by_branch[count.branch_id].append(count)
    codes = dict(db.execute(sa.select(Branch.id, Branch.code).where(Branch.id.in_(by_branch))).all())

    outcomes = _outcome_totals(db, counts)
    branch_ids = list(by_branch)
    found_events = _found_event_counts(db, first, after, branch_ids)
    missing_now = _missing_now_by_branch(db, branch_ids)
    applied_scans = _applied_scans_by_branch(db, counts)

    return [
        _row(
            branch_id,
            by_branch[branch_id],
            outcomes,
            missing_now.get(branch_id, 0),
            found_events[branch_id] + applied_scans.get(branch_id, 0),
        )
        for branch_id in sorted(by_branch, key=lambda b: (codes[b], b))
    ]
