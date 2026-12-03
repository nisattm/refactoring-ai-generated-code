"""Light-weight lookups of the preservation package used by other modules (catalog, reservations, purchasing) and
by the preservation package itself.

Imports only models and rules, so that the other modules can use it without import cycles."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.core.errors import Conflict
from lms.core.money import ZERO
from lms.loans.models import Loan
from lms.preservation import rules
from lms.preservation.models import Budget, RepairJob

# --- budgets ---------------------------------------------------------------------------------


def budget_of(db: Session, branch_id: int, year: int) -> Budget | None:
    return db.scalar(sa.select(Budget).where(Budget.branch_id == branch_id, Budget.year == year))


def jobs_of_budget_year(db: Session, branch_id: int | None, year: int) -> list[RepairJob]:
    """The jobs (of the branch, or of all branches) whose budget year (the year of ``approved_at``) is ``year``."""
    first, after = rules.local_year_range(year)
    stmt = sa.select(RepairJob).where(RepairJob.approved_at >= first, RepairJob.approved_at < after)
    if branch_id is not None:
        stmt = stmt.where(RepairJob.branch_id == branch_id)
    return list(db.scalars(stmt.order_by(RepairJob.id)))


def committed_and_spent(jobs: list[RepairJob]) -> tuple[Decimal, Decimal]:
    """``committed`` (approved and sent jobs: their estimate) and ``spent`` (returned jobs: their actual cost; lost
    jobs: their estimate) over the jobs of one branch and budget year."""
    committed = ZERO
    spent = ZERO
    for job in jobs:
        if job.status in rules.COMMITTED_STATUSES:
            committed += job.estimated_cost
        elif job.status == rules.STATUS_RETURNED:
            spent += job.actual_cost if job.actual_cost is not None else ZERO
        elif job.status == rules.STATUS_LOST:
            spent += job.estimated_cost
    return committed, spent


def budget_totals(db: Session, branch_id: int, year: int) -> tuple[Decimal, Decimal]:
    # The sums stay in Python: the money columns are a custom type, and the rule for ``spent`` picks the actual
    # cost or the estimate for each job, so one shared rule (``committed_and_spent``) serves the report too.
    return committed_and_spent(jobs_of_budget_year(db, branch_id, year))


def budget_available(budget: Budget, committed: Decimal, spent: Decimal) -> Decimal:
    """What is left of the budget after the committed and the spent money."""
    return budget.amount - committed - spent


# --- effects on other modules ---------------------------------------------------------------


def _open_jobs_stmt(*conditions: sa.ColumnElement[bool]) -> sa.Select[tuple[int]]:
    """The ids of the open jobs that satisfy all ``conditions``."""
    return sa.select(RepairJob.id).where(RepairJob.status.in_(rules.OPEN_STATUSES), *conditions)


def open_job_id(db: Session, copy_id: int) -> int | None:
    """The newest open job of the copy."""
    return db.scalar(_open_jobs_stmt(RepairJob.copy_id == copy_id).order_by(RepairJob.id.desc()).limit(1))


def require_no_open_job(db: Session, copy_id: int) -> None:
    """A copy with an open job cannot be repaired or withdrawn directly."""
    job_id = open_job_id(db, copy_id)
    if job_id is not None:
        raise Conflict(
            f"Copy {copy_id} has an open repair job", code="COPY_HAS_REPAIR_JOB", details={"job_id": job_id}
        )


def open_job_ids_of_supplier(db: Session, supplier_id: int) -> list[int]:
    return list(db.scalars(_open_jobs_stmt(RepairJob.supplier_id == supplier_id).order_by(RepairJob.id)))


def expected_back(db: Session, book_id: int, branch_id: int) -> datetime.date | None:
    """The latest ``due_back`` of the book's ``sent`` jobs at the branch."""
    stmt = (
        sa.select(sa.func.max(RepairJob.due_back))
        .join(Copy, Copy.id == RepairJob.copy_id)
        .where(Copy.book_id == book_id, RepairJob.branch_id == branch_id, RepairJob.status == rules.STATUS_SENT)
    )
    return db.scalar(stmt)


# --- lookups in other modules -----------------------------------------------------------------


def damage_loan_id(db: Session, copy: Copy) -> int | None:
    """The id of the last loan of a damaged copy, if the copy came back from it damaged."""
    if copy.status != rules.COPY_DAMAGED:
        return None
    loan = db.scalars(sa.select(Loan).where(Loan.copy_id == copy.id).order_by(Loan.id.desc()).limit(1)).first()
    if loan is not None and loan.status == rules.LOAN_RETURNED and loan.condition_on_return == rules.RETURNED_DAMAGED:
        return loan.id
    return None
