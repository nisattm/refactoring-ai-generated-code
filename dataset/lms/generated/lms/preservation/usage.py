"""Light-weight lookups of the preservation module, used by other modules (catalog, reservations, purchasing) and
by the preservation module itself.

Imports only models and rules, so that the other modules can use it without import cycles."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.core.errors import Conflict
from lms.core.money import ZERO
from lms.loans.models import Loan
from lms.preservation.models import OPEN_STATUSES, Budget, RepairJob
from lms.preservation.rules import (
    COMMITTED_STATUSES,
    LOAN_RETURN_CONDITION_DAMAGED,
    LOAN_RETURNED,
    STATUS_LOST,
    STATUS_RETURNED,
    STATUS_SENT,
    local_year_range,
)

# --- budgets ----------------------------------------------------------------------------------


def budget_of(db: Session, branch_id: int, year: int) -> Budget | None:
    return db.scalar(sa.select(Budget).where(Budget.branch_id == branch_id, Budget.year == year))


def _budget_year_clause(year: int) -> sa.ColumnElement[bool]:
    """The jobs whose budget year (the year of ``approved_at``) is ``year``."""
    first, after = local_year_range(year)
    return sa.and_(RepairJob.approved_at >= first, RepairJob.approved_at < after)


def jobs_of_budget_year(db: Session, branch_id: int | None, year: int) -> list[RepairJob]:
    """The jobs (of the branch, or of all branches) whose budget year (the year of ``approved_at``) is ``year``."""
    stmt = sa.select(RepairJob).where(_budget_year_clause(year))
    if branch_id is not None:
        stmt = stmt.where(RepairJob.branch_id == branch_id)
    return list(db.scalars(stmt.order_by(RepairJob.id)))


def committed_and_spent(jobs: list[RepairJob]) -> tuple[Decimal, Decimal]:
    """``committed`` and ``spent`` over the jobs of one branch and budget year.

    ``committed`` is the estimated cost of the approved and sent jobs. ``spent`` is the actual cost of the returned
    jobs plus the estimated cost of the lost jobs."""
    committed = ZERO
    spent = ZERO
    for job in jobs:
        if job.status in COMMITTED_STATUSES:
            committed += job.estimated_cost
        elif job.status == STATUS_RETURNED:
            spent += job.actual_cost if job.actual_cost is not None else ZERO
        elif job.status == STATUS_LOST:
            spent += job.estimated_cost
    return committed, spent


def budget_totals(db: Session, branch_id: int, year: int) -> tuple[Decimal, Decimal]:
    """``(committed, spent)`` of a branch and budget year, summed in the database (one query grouped by status)."""
    stmt = (
        sa.select(
            RepairJob.status,
            sa.func.sum(RepairJob.estimated_cost),
            sa.func.sum(RepairJob.actual_cost),
        )
        .where(
            RepairJob.branch_id == branch_id,
            _budget_year_clause(year),
            RepairJob.status.in_((*COMMITTED_STATUSES, STATUS_RETURNED, STATUS_LOST)),
        )
        .group_by(RepairJob.status)
    )
    committed = ZERO
    spent = ZERO
    for status, estimated, actual in db.execute(stmt):
        if status in COMMITTED_STATUSES:
            committed += estimated if estimated is not None else ZERO
        elif status == STATUS_RETURNED:
            spent += actual if actual is not None else ZERO
        elif status == STATUS_LOST:
            spent += estimated if estimated is not None else ZERO
    return committed, spent


def budget_available(budget: Budget, committed: Decimal, spent: Decimal) -> Decimal:
    """What is left of the budget after the committed and the spent amounts."""
    return budget.amount - committed - spent


# --- effects on other modules ---------------------------------------------------------------


def _open_jobs_stmt(*conditions: Any) -> sa.Select[tuple[int]]:
    """The ids of the open jobs that fulfil all ``conditions``."""
    return sa.select(RepairJob.id).where(RepairJob.status.in_(OPEN_STATUSES), *conditions)


def open_job_id(db: Session, copy_id: int) -> int | None:
    """The open job of the copy."""
    stmt = _open_jobs_stmt(RepairJob.copy_id == copy_id)
    return db.scalar(stmt.order_by(RepairJob.id.desc()).limit(1))


def require_no_open_job(db: Session, copy_id: int) -> None:
    """A copy with an open job cannot be repaired or withdrawn directly."""
    job_id = open_job_id(db, copy_id)
    if job_id is not None:
        raise Conflict(
            f"Copy {copy_id} has an open repair job", code="COPY_HAS_REPAIR_JOB", details={"job_id": job_id}
        )


def open_job_ids_of_supplier(db: Session, supplier_id: int) -> list[int]:
    stmt = _open_jobs_stmt(RepairJob.supplier_id == supplier_id)
    return list(db.scalars(stmt.order_by(RepairJob.id)))


def expected_back(db: Session, book_id: int, branch_id: int) -> datetime.date | None:
    """The latest ``due_back`` of the book's ``sent`` jobs at the branch."""
    stmt = (
        sa.select(sa.func.max(RepairJob.due_back))
        .join(Copy, Copy.id == RepairJob.copy_id)
        .where(Copy.book_id == book_id, RepairJob.branch_id == branch_id, RepairJob.status == STATUS_SENT)
    )
    return db.scalar(stmt)


# --- loans ------------------------------------------------------------------------------------


def damage_loan_id(db: Session, copy_id: int) -> int | None:
    """The last loan of the copy, if it was returned damaged."""
    loan = db.scalars(sa.select(Loan).where(Loan.copy_id == copy_id).order_by(Loan.id.desc()).limit(1)).first()
    if loan is not None and loan.status == LOAN_RETURNED and loan.condition_on_return == LOAN_RETURN_CONDITION_DAMAGED:
        return loan.id
    return None
