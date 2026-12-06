"""Read-only queries on the data of a count, shared by the count, closing and report code."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.inventory import rules
from lms.inventory.models import ExpectedCopy, InventoryLine, InventoryScan
from lms.inventory.schemas import ProblemsOut, ProgressOut, SummaryOut


def expected_ids(db: Session, count_id: int) -> list[int]:
    return list(
        db.scalars(sa.select(ExpectedCopy.copy_id).where(ExpectedCopy.count_id == count_id).order_by(ExpectedCopy.copy_id))
    )


def scanned_copy_ids(db: Session, count_id: int) -> set[int]:
    """The copies that have at least one scan in the count."""
    return set(
        db.scalars(
            sa.select(InventoryScan.copy_id).where(InventoryScan.count_id == count_id, InventoryScan.copy_id.is_not(None))
        )
    )


def missing_line_count(db: Session, count_id: int) -> int:
    return (
        db.scalar(
            sa.select(sa.func.count())
            .select_from(InventoryLine)
            .where(InventoryLine.count_id == count_id, InventoryLine.outcome == rules.OUTCOME_MISSING)
        )
        or 0
    )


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
    found = rows.get(rules.OUTCOME_FOUND, 0)
    missing = rows.get(rules.OUTCOME_MISSING, 0)
    moved = rows.get(rules.OUTCOME_MOVED, 0)
    return SummaryOut(
        expected=found + missing + moved,
        found=found,
        missing=missing,
        moved=moved,
        accuracy=rules.accuracy(found, missing),
    )


def progress_of(db: Session, count_id: int, expected: int) -> ProgressOut:
    """LIB-INV-05."""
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
    result_counts = dict(
        db.execute(
            sa.select(InventoryScan.result, sa.func.count())
            .where(InventoryScan.count_id == count_id)
            .group_by(InventoryScan.result)
        ).all()
    )
    problems = ProblemsOut(**{name: result_counts.get(name, 0) for name in rules.PROBLEM_RESULTS})
    return ProgressOut(
        expected=expected, scanned_expected=scanned_expected, remaining=expected - scanned_expected, problems=problems
    )
