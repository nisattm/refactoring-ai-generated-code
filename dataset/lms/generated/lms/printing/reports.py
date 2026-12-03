"""Printing report: the printed jobs, failed jobs, revenue and packs sold of each branch with printers."""

from __future__ import annotations

import collections
import datetime
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.money import ZERO, format_amount
from lms.fines.models import Fee
from lms.members.models import Member
from lms.printing import quota
from lms.printing.models import FAILED, RELEASED_STATUSES, Printer, PrintJob, PrintPack
from lms.printing.schemas import PrintingReportOut

JobAndFee = tuple[PrintJob, Fee | None]


def _fee_totals(rows: Sequence[JobAndFee]) -> tuple[str, str]:
    """The formatted revenue (fees that are not waived) and the refunds pending (paid amounts of failed jobs)."""
    revenue = ZERO
    pending = ZERO
    for job, fee in rows:
        if fee is None:
            continue
        if fee.status != "waived":
            revenue += fee.amount
        if job.status == FAILED:
            pending += fee.paid_amount
    return format_amount(revenue), format_amount(pending)


def _branch_row(branch_id: int, rows: Sequence[JobAndFee], packs_sold: int) -> PrintingReportOut:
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
        revenue=revenue,
        packs_sold=packs_sold,
        jobs_failed=sum(1 for j in jobs if j.status == FAILED),
        refunds_pending=pending,
    )


def _released_jobs_by_branch(
    db: Session, start: datetime.datetime, end: datetime.datetime
) -> dict[int, list[JobAndFee]]:
    """The released jobs (printed or failed) in ``[start, end)`` with their fees, grouped by branch of the printer."""
    stmt = (
        sa.select(Printer.branch_id, PrintJob, Fee)
        .select_from(PrintJob)
        .join(Printer, Printer.id == PrintJob.printer_id)
        .outerjoin(Fee, Fee.id == PrintJob.fee_id)
        .where(
            PrintJob.status.in_(RELEASED_STATUSES),
            PrintJob.released_at >= start,
            PrintJob.released_at < end,
        )
    )
    by_branch: dict[int, list[JobAndFee]] = collections.defaultdict(list)
    for branch_id, job, fee in db.execute(stmt):
        by_branch[branch_id].append((job, fee))
    return by_branch


def _packs_sold_by_branch(db: Session, first: datetime.date, last: datetime.date) -> dict[int, int]:
    """The packs bought in ``[first, last]``, counted by home branch of the member."""
    stmt = (
        sa.select(Member.home_branch_id, sa.func.count())
        .select_from(PrintPack)
        .join(Member, Member.id == PrintPack.member_id)
        .where(PrintPack.bought_on >= first, PrintPack.bought_on <= last)
        .group_by(Member.home_branch_id)
    )
    return {branch_id: count for branch_id, count in db.execute(stmt)}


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
    jobs_by_branch = _released_jobs_by_branch(db, start, end)
    packs_by_branch = _packs_sold_by_branch(db, first, last)
    return [
        _branch_row(branch, jobs_by_branch.get(branch, []), packs_by_branch.get(branch, 0)) for branch in branch_ids
    ]
