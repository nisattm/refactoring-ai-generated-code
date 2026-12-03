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
from lms.printing.models import FAILED, RELEASED_STATUSES, Printer, PrintJob, PrintPack
from lms.printing.schemas import PrintingReportOut

JobWithFee = tuple[PrintJob, Fee | None]


def _fee_totals(jobs: Sequence[JobWithFee]) -> tuple[Decimal, Decimal]:
    """The revenue (fees that are not waived) and the refunds pending (paid amount of the failed jobs' fees)."""
    revenue = ZERO
    pending = ZERO
    for job, fee in jobs:
        if fee is None:
            continue
        if fee.status != "waived":
            revenue += fee.amount
        if job.status == FAILED:
            pending += fee.paid_amount
    return revenue, pending


def _branch_row(branch_id: int, jobs: Sequence[JobWithFee], packs_sold: int) -> PrintingReportOut:
    printed = [job for job, _ in jobs]
    revenue, pending = _fee_totals(jobs)
    return PrintingReportOut(
        branch_id=branch_id,
        jobs_printed=len(printed),
        pages=sum(j.printed_pages for j in printed),
        color_pages=sum(j.printed_pages for j in printed if j.color),
        sheets=sum(j.sheets for j in printed),
        free_pages=sum(j.free_pages for j in printed),
        pack_pages=sum(j.pack_pages for j in printed),
        charged_pages=sum(j.charged_pages for j in printed),
        revenue=format_amount(revenue),
        packs_sold=packs_sold,
        jobs_failed=sum(1 for j in printed if j.status == FAILED),
        refunds_pending=format_amount(pending),
    )


def _jobs_by_branch(
    db: Session, branch_ids: list[int], start: datetime.datetime, end: datetime.datetime
) -> dict[int, list[JobWithFee]]:
    """The released jobs of the branches in the interval, with their fees, in one query."""
    stmt = (
        sa.select(Printer.branch_id, PrintJob, Fee)
        .join(Printer, Printer.id == PrintJob.printer_id)
        .outerjoin(Fee, Fee.id == PrintJob.fee_id)
        .where(
            Printer.branch_id.in_(branch_ids),
            PrintJob.status.in_(RELEASED_STATUSES),
            PrintJob.released_at >= start,
            PrintJob.released_at < end,
        )
    )
    grouped: dict[int, list[JobWithFee]] = defaultdict(list)
    for branch_id, job, fee in db.execute(stmt):
        grouped[branch_id].append((job, fee))
    return grouped


def _packs_sold_by_branch(
    db: Session, branch_ids: list[int], first: datetime.date, last: datetime.date
) -> dict[int, int]:
    """The packs bought in the interval by the members of each branch, in one grouped query."""
    stmt = (
        sa.select(Member.home_branch_id, sa.func.count())
        .select_from(PrintPack)
        .join(Member, Member.id == PrintPack.member_id)
        .where(Member.home_branch_id.in_(branch_ids), PrintPack.bought_on >= first, PrintPack.bought_on <= last)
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
    if not branch_ids:
        return []
    jobs = _jobs_by_branch(db, branch_ids, start, end)
    packs = _packs_sold_by_branch(db, branch_ids, first, last)
    return [_branch_row(bid, jobs.get(bid, []), packs.get(bid, 0)) for bid in branch_ids]
