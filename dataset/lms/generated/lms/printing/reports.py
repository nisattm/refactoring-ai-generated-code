"""Printing report: one row per branch with printers."""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.money import ZERO, format_amount
from lms.fines.models import Fee
from lms.members.models import Member
from lms.printing import quota
from lms.printing.models import JOB_FAILED, RELEASED_STATUSES, Printer, PrintJob, PrintPack
from lms.printing.schemas import PrintingReportOut

_JobWithFee = tuple[PrintJob, Fee | None]


def _fee_totals(rows: Sequence[_JobWithFee]) -> tuple[Decimal, Decimal]:
    """The revenue (fees that are not waived) and the pending refunds (paid parts of the fees of failed jobs)."""
    revenue = ZERO
    pending = ZERO
    for job, fee in rows:
        if fee is None:
            continue
        if fee.status != "waived":
            revenue += fee.amount
        if job.status == JOB_FAILED:
            pending += fee.paid_amount
    return revenue, pending


def _branch_row(branch_id: int, rows: Sequence[_JobWithFee], packs_sold: int) -> PrintingReportOut:
    jobs = [job for job, _ in rows]
    revenue, pending = _fee_totals(rows)
    return PrintingReportOut(
        branch_id=branch_id,
        jobs_printed=len(jobs),
        pages=sum(j.printed_pages for j in jobs),
        color_pages=sum(j.printed_pages for j in jobs if j.color),
        sheets=sum(j.sheets for j in jobs),
        free_pages=sum(j.free_pages for j in jobs),
        pack_pages=sum(j.pack_pages for j in jobs),
        charged_pages=sum(j.charged_pages for j in jobs),
        revenue=format_amount(revenue),
        packs_sold=packs_sold,
        jobs_failed=sum(1 for j in jobs if j.status == JOB_FAILED),
        refunds_pending=format_amount(pending),
    )


def printing_report(
    db: Session, first: datetime.date, last: datetime.date, branch_id: int | None
) -> list[PrintingReportOut]:
    """One row per branch with printers, ordered by branch ``code``."""
    start = quota.day_bounds(first)[0]
    end = quota.day_bounds(last)[1]
    branch_stmt = (
        sa.select(Branch.id).where(Branch.id.in_(sa.select(Printer.branch_id))).order_by(Branch.code, Branch.id)
    )
    if branch_id is not None:
        branch_stmt = branch_stmt.where(Branch.id == branch_id)
    branch_ids = list(db.scalars(branch_stmt))
    if not branch_ids:
        return []

    # the released jobs of all branches with their fees, and the packs sold per branch, in one query each
    job_stmt = (
        sa.select(Printer.branch_id, PrintJob, Fee)
        .select_from(PrintJob)
        .join(Printer, Printer.id == PrintJob.printer_id)
        .outerjoin(Fee, Fee.id == PrintJob.fee_id)
        .where(
            Printer.branch_id.in_(branch_ids),
            PrintJob.status.in_(RELEASED_STATUSES),
            PrintJob.released_at >= start,
            PrintJob.released_at < end,
        )
    )
    jobs_of_branch: defaultdict[int, list[_JobWithFee]] = defaultdict(list)
    for job_branch_id, job, fee in db.execute(job_stmt):
        jobs_of_branch[job_branch_id].append((job, fee))
    pack_stmt = (
        sa.select(Member.home_branch_id, sa.func.count())
        .select_from(PrintPack)
        .join(Member, Member.id == PrintPack.member_id)
        .where(Member.home_branch_id.in_(branch_ids), PrintPack.bought_on >= first, PrintPack.bought_on <= last)
        .group_by(Member.home_branch_id)
    )
    packs_of_branch = {home_branch_id: count for home_branch_id, count in db.execute(pack_stmt)}
    return [_branch_row(bid, jobs_of_branch[bid], packs_of_branch.get(bid, 0)) for bid in branch_ids]
