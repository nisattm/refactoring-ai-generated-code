"""Visits report: visits, average length, peak occupancy, day pass revenue and denied scans per branch."""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.models import PASS_SOLD_STATUSES, DayPass, DeniedScan, Visit
from lms.access.rules import MINUTES_STEP
from lms.access.schemas import VisitsReportOut
from lms.access.usage import day_window
from lms.branches.models import Branch
from lms.core.money import ZERO, format_amount


def peak_occupancy(visits: list[Visit]) -> int:
    """The most visits open at the same time; a visit ending at ``t`` is not open at ``t``."""
    events: list[tuple[datetime.datetime, int]] = []
    for visit in visits:
        events.append((visit.entered_at, 1))
        if visit.left_at is not None:
            events.append((visit.left_at, -1))
    events.sort(key=lambda e: (e[0], e[1]))  # an end (-1) sorts before a start (+1) at the same time
    peak = current = 0
    for _, delta in events:
        current += delta
        peak = max(peak, current)
    return peak


def _round_one_decimal(value: Decimal) -> Decimal:
    return value.quantize(MINUTES_STEP, rounding=ROUND_HALF_UP)


def _mean_minutes(visits: list[Visit]) -> str | None:
    ended = [(v.left_at - v.entered_at).total_seconds() for v in visits if v.left_at is not None]
    if not ended:
        return None
    mean = _round_one_decimal(Decimal(sum(ended)) / Decimal(len(ended)) / Decimal(60))
    return format(mean, "f")


def _group_visits(
    db: Session, start: datetime.datetime, end: datetime.datetime, branch_id: int | None
) -> dict[int, list[Visit]]:
    """The visits that began in the range, by branch, in the order of their ids."""
    stmt = sa.select(Visit).where(Visit.entered_at >= start, Visit.entered_at < end).order_by(Visit.id)
    if branch_id is not None:
        stmt = stmt.where(Visit.branch_id == branch_id)
    by_branch: dict[int, list[Visit]] = {}
    for visit in db.scalars(stmt):
        by_branch.setdefault(visit.branch_id, []).append(visit)
    return by_branch


def _revenue_by_branch(
    db: Session, branch_ids: list[int], start: datetime.datetime, end: datetime.datetime
) -> dict[int, Decimal]:
    """The prices of the day passes sold in the range, added up per branch."""
    stmt = sa.select(DayPass.branch_id, DayPass.price).where(
        DayPass.branch_id.in_(branch_ids),
        DayPass.status.in_(PASS_SOLD_STATUSES),
        DayPass.sold_at >= start,
        DayPass.sold_at < end,
    )
    revenue: dict[int, Decimal] = {}
    for bid, price in db.execute(stmt):
        revenue[bid] = revenue.get(bid, ZERO) + price
    return revenue


def _denied_by_branch(
    db: Session, branch_ids: list[int], start: datetime.datetime, end: datetime.datetime
) -> dict[int, int]:
    stmt = (
        sa.select(DeniedScan.branch_id, sa.func.count())
        .where(DeniedScan.branch_id.in_(branch_ids), DeniedScan.at >= start, DeniedScan.at < end)
        .group_by(DeniedScan.branch_id)
    )
    return {bid: count for bid, count in db.execute(stmt)}


def _branch_row(branch_id: int, visits: list[Visit], revenue: Decimal, denied: int) -> VisitsReportOut:
    members = [v for v in visits if v.member_id is not None]
    return VisitsReportOut(
        branch_id=branch_id,
        visits=len(visits),
        member_visits=len(members),
        unique_members=len({v.member_id for v in members}),
        pass_visits=len(visits) - len(members),
        average_minutes=_mean_minutes(visits),
        peak_occupancy=peak_occupancy(visits),
        pass_revenue=format_amount(revenue),
        denied=denied,
    )


def visits_report(
    db: Session, first: datetime.date, last: datetime.date, branch_id: int | None
) -> list[VisitsReportOut]:
    start, end = day_window(first, last)
    by_branch = _group_visits(db, start, end, branch_id)
    if not by_branch:
        return []
    branch_ids = list(by_branch)
    codes = dict(db.execute(sa.select(Branch.id, Branch.code).where(Branch.id.in_(branch_ids))).all())
    revenue = _revenue_by_branch(db, branch_ids, start, end)
    denied = _denied_by_branch(db, branch_ids, start, end)
    return [
        _branch_row(bid, by_branch[bid], revenue.get(bid, ZERO), denied.get(bid, 0))
        for bid in sorted(by_branch, key=lambda b: (codes[b], b))
    ]
