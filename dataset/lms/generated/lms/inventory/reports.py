"""Inventory report: how well the applied counts of a year matched the shelves, by branch."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.models import AuditEntry
from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.inventory import rules
from lms.inventory.models import InventoryCount, InventoryLine, InventoryScan
from lms.inventory.schemas import InventoryReportRowOut


def _applied_counts(db: Session, year: int) -> list[InventoryCount]:
    """The counts applied in ``year`` (local time), by id."""
    first, after = rules.local_year_range(year)
    return list(
        db.scalars(
            sa.select(InventoryCount)
            .where(
                InventoryCount.status == rules.COUNT_APPLIED,
                InventoryCount.applied_at >= first,
                InventoryCount.applied_at < after,
            )
            .order_by(InventoryCount.id)
        )
    )


def _outcomes_by_count(db: Session, count_ids: Sequence[int]) -> dict[int, Counter[str]]:
    outcomes: dict[int, Counter[str]] = defaultdict(Counter)
    for count_id, outcome, n in db.execute(
        sa.select(InventoryLine.count_id, InventoryLine.outcome, sa.func.count())
        .where(InventoryLine.count_id.in_(count_ids))
        .group_by(InventoryLine.count_id, InventoryLine.outcome)
    ):
        outcomes[count_id][outcome] = n
    return outcomes


def _found_events_by_branch(db: Session, year: int, branch_ids: Mapping[int, object]) -> Counter[int]:
    """The audit events of copies marked as found in ``year``, by the branch the copy was found in."""
    first, after = rules.local_year_range(year)
    found_events: Counter[int] = Counter()
    for (details,) in db.execute(
        sa.select(AuditEntry.details).where(
            AuditEntry.event == rules.EVENT_COPY_FOUND, AuditEntry.at >= first, AuditEntry.at < after
        )
    ):
        branch_id = details.get("branch_id") if isinstance(details, dict) else None
        if branch_id in branch_ids:
            found_events[branch_id] += 1
    return found_events


def _missing_now_by_branch(db: Session, branch_ids: Sequence[int]) -> dict[int, int]:
    """The copies that are missing now, by branch."""
    rows = db.execute(
        sa.select(Copy.current_branch_id, sa.func.count())
        .where(Copy.current_branch_id.in_(branch_ids), Copy.status == rules.COPY_MISSING)
        .group_by(Copy.current_branch_id)
    )
    return dict(rows.all())


def _applied_scans_by_count(db: Session, count_ids: Sequence[int]) -> dict[int, int]:
    """The scans of lost copies that were found again and applied, by count."""
    rows = db.execute(
        sa.select(InventoryScan.count_id, sa.func.count())
        .where(
            InventoryScan.count_id.in_(count_ids),
            InventoryScan.result == rules.RESULT_FOUND_LOST,
            InventoryScan.applied.is_(True),
        )
        .group_by(InventoryScan.count_id)
    )
    return dict(rows.all())


def _row_for_branch(
    branch_id: int,
    branch_counts: Sequence[InventoryCount],
    outcomes: Mapping[int, Counter[str]],
    missing_now: int,
    found_events: int,
    applied_scans: int,
) -> InventoryReportRowOut:
    totals: Counter[str] = Counter()
    for count in branch_counts:
        totals.update(outcomes.get(count.id, {}))
    found = totals[rules.OUTCOME_FOUND]
    missing = totals[rules.OUTCOME_MISSING]
    moved = totals[rules.OUTCOME_MOVED]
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
        found_again=found_events + applied_scans,
    )


def inventory_report(db: Session, year: int) -> list[InventoryReportRowOut]:
    """One row per branch with a count applied in ``year``, ordered by branch code."""
    counts = _applied_counts(db, year)
    if not counts:
        return []
    by_branch: dict[int, list[InventoryCount]] = defaultdict(list)
    for count in counts:
        by_branch[count.branch_id].append(count)
    codes = dict(db.execute(sa.select(Branch.id, Branch.code).where(Branch.id.in_(list(by_branch)))).all())

    outcomes = _outcomes_by_count(db, [c.id for c in counts])
    found_events = _found_events_by_branch(db, year, by_branch)
    missing_now = _missing_now_by_branch(db, list(by_branch))
    applied_scans = _applied_scans_by_count(db, [c.id for c in counts])

    return [
        _row_for_branch(
            branch_id,
            by_branch[branch_id],
            outcomes,
            missing_now.get(branch_id, 0),
            found_events[branch_id],
            sum(applied_scans.get(c.id, 0) for c in by_branch[branch_id]),
        )
        for branch_id in sorted(by_branch, key=lambda b: (codes[b], b))
    ]
