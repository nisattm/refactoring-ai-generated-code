"""Inventory report: one row for each branch with a count applied in a year."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.models import AuditEntry
from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.inventory import rules
from lms.inventory.models import InventoryCount, InventoryLine, InventoryScan
from lms.inventory.schemas import InventoryReportRowOut


class _BranchFacts(NamedTuple):
    """What the report needs besides the counts of a branch; all are keyed by count or branch id."""

    outcomes: dict[int, Counter[str]]
    found_events: Counter[int]
    missing_now: Counter[int]
    applied_scans: Counter[int]


def _applied_counts(db: Session, year: int) -> list[InventoryCount]:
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


def _outcomes_by_count(db: Session, count_ids: list[int]) -> dict[int, Counter[str]]:
    outcomes: dict[int, Counter[str]] = defaultdict(Counter)
    for count_id, outcome, n in db.execute(
        sa.select(InventoryLine.count_id, InventoryLine.outcome, sa.func.count())
        .where(InventoryLine.count_id.in_(count_ids))
        .group_by(InventoryLine.count_id, InventoryLine.outcome)
    ):
        outcomes[count_id][outcome] = n
    return outcomes


def _found_events_by_branch(db: Session, year: int, branch_ids: set[int]) -> Counter[int]:
    """The number of audit events of copies marked as found in ``year``, for each branch."""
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


def _missing_now_by_branch(db: Session, branch_ids: set[int]) -> Counter[int]:
    rows = db.execute(
        sa.select(Copy.current_branch_id, sa.func.count())
        .where(Copy.current_branch_id.in_(branch_ids), Copy.status == rules.COPY_MISSING)
        .group_by(Copy.current_branch_id)
    )
    return Counter(dict(rows.tuples().all()))


def _applied_scans_by_branch(db: Session, count_ids: list[int]) -> Counter[int]:
    """The scans of lost copies that applying a count restored, for each branch of the counts."""
    rows = db.execute(
        sa.select(InventoryCount.branch_id, sa.func.count())
        .select_from(InventoryScan)
        .join(InventoryCount, InventoryCount.id == InventoryScan.count_id)
        .where(
            InventoryScan.count_id.in_(count_ids),
            InventoryScan.result == rules.RESULT_FOUND_LOST,
            InventoryScan.applied.is_(True),
        )
        .group_by(InventoryCount.branch_id)
    )
    return Counter(dict(rows.tuples().all()))


def _row_for_branch(branch_id: int, counts: list[InventoryCount], facts: _BranchFacts) -> InventoryReportRowOut:
    found = sum(facts.outcomes[c.id][rules.OUTCOME_FOUND] for c in counts)
    missing = sum(facts.outcomes[c.id][rules.OUTCOME_MISSING] for c in counts)
    moved = sum(facts.outcomes[c.id][rules.OUTCOME_MOVED] for c in counts)
    last = max(c.applied_at for c in counts if c.applied_at is not None)
    return InventoryReportRowOut(
        branch_id=branch_id,
        counts_applied=len(counts),
        last_applied_on=last.date().isoformat(),
        expected=found + missing + moved,
        found=found,
        missing=missing,
        accuracy=rules.format_accuracy(rules.accuracy(found, missing)),
        missing_now=facts.missing_now[branch_id],
        found_again=facts.found_events[branch_id] + facts.applied_scans[branch_id],
    )


def inventory_report(db: Session, year: int) -> list[InventoryReportRowOut]:
    """One row per branch with a count applied in ``year``, ordered by branch code."""
    counts = _applied_counts(db, year)
    if not counts:
        return []
    by_branch: dict[int, list[InventoryCount]] = defaultdict(list)
    for count in counts:
        by_branch[count.branch_id].append(count)
    branch_ids = set(by_branch)
    count_ids = [c.id for c in counts]
    codes = dict(db.execute(sa.select(Branch.id, Branch.code).where(Branch.id.in_(branch_ids))).tuples().all())
    facts = _BranchFacts(
        outcomes=_outcomes_by_count(db, count_ids),
        found_events=_found_events_by_branch(db, year, branch_ids),
        missing_now=_missing_now_by_branch(db, branch_ids),
        applied_scans=_applied_scans_by_branch(db, count_ids),
    )
    return [
        _row_for_branch(branch_id, by_branch[branch_id], facts)
        for branch_id in sorted(by_branch, key=lambda b: (codes[b], b))
    ]
