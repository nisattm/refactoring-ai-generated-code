"""Repair suggestions and the reports on preservation costs and damage recovery."""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.core.money import ZERO, format_amount
from lms.fines.models import Fee
from lms.loans.models import Loan
from lms.preservation import rules, usage
from lms.preservation.models import OPEN_STATUSES, Budget, RepairJob
from lms.preservation.schemas import (
    PreservationReportOut,
    RecoveryOut,
    RecoveryTotalsOut,
    SuggestionOut,
)

_AVERAGE_DAYS_QUANTUM = Decimal("0.1")  # the average duration is shown with one decimal place


def _reason_for(status: str, condition: str, loan_count: int) -> str | None:
    """Why a copy should be repaired, or ``None`` if it need not be."""
    if status == rules.COPY_DAMAGED:
        return "damaged"
    if condition == rules.CONDITION_FRAGILE:
        return "fragile"
    if condition == rules.CONDITION_WORN and loan_count >= rules.WORN_LOANS:
        return "worn_and_used"
    return None


def suggestions(db: Session, branch_id: int) -> list[SuggestionOut]:
    """The copies of the branch that should be repaired and have no open job."""
    open_jobs = sa.select(RepairJob.copy_id).where(RepairJob.status.in_(OPEN_STATUSES))
    loans = sa.select(sa.func.count()).select_from(Loan).where(Loan.copy_id == Copy.id).scalar_subquery()
    copies = db.execute(
        sa.select(Copy.id, Copy.barcode, Copy.status, Copy.condition, loans)
        .where(
            Copy.current_branch_id == branch_id,
            Copy.status.in_(rules.SENDABLE_COPY_STATUSES),
            Copy.id.not_in(open_jobs),
        )
        .order_by(Copy.id)
    )
    items: list[SuggestionOut] = []
    for copy_id, barcode, status, condition, loan_count in copies:
        reason = _reason_for(status, condition, loan_count)
        if reason is not None:
            items.append(SuggestionOut(copy_id=copy_id, barcode=barcode, reason=reason))
    return items


def _average_days(jobs: list[RepairJob]) -> str | None:
    days = [
        (j.returned_at.date() - j.sent_at.date()).days
        for j in jobs
        if j.returned_at is not None and j.sent_at is not None
    ]
    if not days:
        return None
    mean = (Decimal(sum(days)) / Decimal(len(days))).quantize(_AVERAGE_DAYS_QUANTUM, rounding=ROUND_HALF_UP)
    return format(mean, "f")


def _branch_codes(db: Session, branch_ids: set[int]) -> dict[int, str]:
    rows = db.execute(sa.select(Branch.id, Branch.code).where(Branch.id.in_(branch_ids)))
    return {branch_id: code for branch_id, code in rows}


def _row_for(
    branch_id: int, budget: Budget | None, jobs: list[RepairJob], today: datetime.date
) -> PreservationReportOut:
    committed, spent = usage.committed_and_spent(jobs)
    returned = [j for j in jobs if j.status == rules.STATUS_RETURNED]
    return PreservationReportOut(
        branch_id=branch_id,
        budget=format_amount(budget.amount) if budget is not None else None,
        committed=format_amount(committed),
        spent=format_amount(spent),
        jobs_returned=len(returned),
        repaired=sum(1 for j in returned if j.outcome == rules.OUTCOME_REPAIRED),
        unrepairable=sum(1 for j in returned if j.outcome == rules.OUTCOME_UNREPAIRABLE),
        lost=sum(1 for j in jobs if j.status == rules.STATUS_LOST),
        average_days=_average_days(returned),
        overdue_now=sum(1 for j in jobs if j.is_overdue(today)),
    )


def preservation_report(db: Session, today: datetime.date, year: int) -> list[PreservationReportOut]:
    """One row per branch with a budget or a job approved in ``year``, ordered by branch code."""
    budgets = {b.branch_id: b for b in db.scalars(sa.select(Budget).where(Budget.year == year))}
    by_branch: dict[int, list[RepairJob]] = defaultdict(list)
    for job in usage.jobs_of_budget_year(db, None, year):
        by_branch[job.branch_id].append(job)
    branch_ids = set(budgets) | set(by_branch)
    if not branch_ids:
        return []
    codes = _branch_codes(db, branch_ids)
    return [
        _row_for(branch_id, budgets.get(branch_id), by_branch.get(branch_id, []), today)
        for branch_id in sorted(branch_ids, key=lambda b: (codes[b], b))
    ]


def _damage_fees_by_loan(db: Session, loan_ids: set[int]) -> dict[int, Decimal]:
    """The sum of the damage fees of each loan, in one query."""
    stmt = (
        sa.select(Fee.loan_id, sa.func.sum(Fee.amount))
        .where(Fee.loan_id.in_(loan_ids), Fee.kind == rules.FEE_KIND_DAMAGE)
        .group_by(Fee.loan_id)
    )
    return {loan_id: total for loan_id, total in db.execute(stmt)}


def _recovery_row(job: RepairJob, member_id: int, damage_fee: Decimal) -> RecoveryOut:
    actual = job.actual_cost if job.actual_cost is not None else ZERO
    return RecoveryOut(
        job_id=job.id,
        copy_id=job.copy_id,
        loan_id=job.loan_id,
        member_id=member_id,
        damage_fee=format_amount(damage_fee),
        actual_cost=format_amount(actual),
        difference=format_amount(damage_fee - actual),
    )


def damage_recovery(
    db: Session, first: datetime.date, last: datetime.date
) -> tuple[list[RecoveryOut], RecoveryTotalsOut]:
    """The returned jobs with a damage loan and ``returned_at`` in the range, and the totals."""
    start, end = rules.local_day_range(first, last)
    rows = db.execute(
        sa.select(RepairJob, Loan.member_id)
        .join(Loan, Loan.id == RepairJob.loan_id)
        .where(
            RepairJob.status == rules.STATUS_RETURNED,
            RepairJob.returned_at >= start,
            RepairJob.returned_at < end,
        )
        .order_by(RepairJob.returned_at, RepairJob.id)
    ).all()
    fees = _damage_fees_by_loan(db, {job.loan_id for job, _ in rows}) if rows else {}
    items = [_recovery_row(job, member_id, fees.get(job.loan_id, ZERO)) for job, member_id in rows]
    fees_total = sum((fees.get(job.loan_id, ZERO) for job, _ in rows), ZERO)
    costs_total = sum((job.actual_cost if job.actual_cost is not None else ZERO for job, _ in rows), ZERO)
    totals = RecoveryTotalsOut(
        damage_fees=format_amount(fees_total),
        costs=format_amount(costs_total),
        difference=format_amount(fees_total - costs_total),
    )
    return items, totals
