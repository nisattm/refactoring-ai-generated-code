"""Printing report (LIB-PRT-44, LIB-PRT-45)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.money import ZERO, format_amount
from lms.fines.models import Fee
from lms.members.models import Member
from lms.printing import quota
from lms.printing.models import FEE_WAIVED, JOB_FAILED, JOB_PRINTED, Printer, PrintJob, PrintPack
from lms.printing.schemas import PrintingReportOut


def _jobs_by_branch(
    db: Session, start: datetime.datetime, end: datetime.datetime, branch_ids: list[int]
) -> dict[int, list[tuple[PrintJob, Fee | None]]]:
    """The printed and failed jobs released in ``[start, end)`` with their fee, grouped by the branch of the
    printer."""
    stmt = (
        sa.select(PrintJob, Printer.branch_id, Fee)
        .join(Printer, Printer.id == PrintJob.printer_id)
        .outerjoin(Fee, Fee.id == PrintJob.fee_id)
        .where(
            Printer.branch_id.in_(branch_ids),
            PrintJob.status.in_((JOB_PRINTED, JOB_FAILED)),
            PrintJob.released_at >= start,
            PrintJob.released_at < end,
        )
        .order_by(PrintJob.id)
    )
    grouped: dict[int, list[tuple[PrintJob, Fee | None]]] = {}
    for job, branch_id, fee in db.execute(stmt):
        grouped.setdefault(branch_id, []).append((job, fee))
    return grouped


def _packs_by_branch(
    db: Session, first: datetime.date, last: datetime.date, branch_ids: list[int]
) -> dict[int, int]:
    """The packs bought on ``first`` to ``last`` (inclusive), grouped by the home branch of the member."""
    stmt = (
        sa.select(Member.home_branch_id, sa.func.count())
        .select_from(PrintPack)
        .join(Member, Member.id == PrintPack.member_id)
        .where(Member.home_branch_id.in_(branch_ids), PrintPack.bought_on >= first, PrintPack.bought_on <= last)
        .group_by(Member.home_branch_id)
    )
    return {branch_id: count for branch_id, count in db.execute(stmt)}


def _branch_row(branch_id: int, jobs: list[tuple[PrintJob, Fee | None]], packs: int) -> PrintingReportOut:
    revenue = ZERO
    pending = ZERO
    for job, fee in jobs:
        if fee is None:
            continue
        if fee.status != FEE_WAIVED:
            revenue += fee.amount
        if job.status == JOB_FAILED:
            pending += fee.paid_amount
    return PrintingReportOut(
        branch_id=branch_id,
        jobs_printed=len(jobs),
        pages=sum(job.printed_pages for job, _ in jobs),
        color_pages=sum(job.printed_pages for job, _ in jobs if job.color),
        sheets=sum(job.sheets for job, _ in jobs),
        free_pages=sum(job.free_pages for job, _ in jobs),
        pack_pages=sum(job.pack_pages for job, _ in jobs),
        charged_pages=sum(job.charged_pages for job, _ in jobs),
        revenue=format_amount(revenue),
        packs_sold=packs,
        jobs_failed=sum(1 for job, _ in jobs if job.status == JOB_FAILED),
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
    jobs = _jobs_by_branch(db, start, end, branch_ids)
    packs = _packs_by_branch(db, first, last, branch_ids)
    return [_branch_row(bid, jobs.get(bid, []), packs.get(bid, 0)) for bid in branch_ids]
