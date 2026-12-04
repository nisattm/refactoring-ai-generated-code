"""Visits report: visits, peak occupancy, day pass revenue and refused scans per branch."""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.models import PASS_SOLD_STATUSES, DayPass, DeniedScan, Visit
from lms.access.schemas import VisitsReportOut
from lms.access.usage import day_window
from lms.branches.models import Branch
from lms.core.money import ZERO, format_amount

ONE_DECIMAL = Decimal("0.1")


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


def _round_one_decimal(value: Decimal) -> str:
    return format(value.quantize(ONE_DECIMAL, rounding=ROUND_HALF_UP), "f")


def _mean_minutes(visits: list[Visit]) -> str | None:
    ended = [(v.left_at - v.entered_at).total_seconds() for v in visits if v.left_at is not None]
    if not ended:
        return None
    return _round_one_decimal(Decimal(sum(ended)) / Decimal(len(ended)) / Decimal(60))


def _group_visits(
    db: Session, start: datetime.datetime, end: datetime.datetime, branch_id: int | None
) -> dict[int, list[Visit]]:
    """The visits that started in the window, by branch, in the order of their ids."""
    stmt = sa.select(Visit).where(Visit.entered_at >= start, Visit.entered_at < end).order_by(Visit.id)
    if branch_id is not None:
        stmt = stmt.where(Visit.branch_id == branch_id)
    by_branch: dict[int, list[Visit]] = {}
    for visit in db.scalars(stmt):
        by_branch.setdefault(visit.branch_id, []).append(visit)
    return by_branch


def _pass_revenue(
    db: Session, start: datetime.datetime, end: datetime.datetime, branch_ids: list[int]
) -> dict[int, Decimal]:
    """The price of the passes sold in the window and not cancelled, summed by branch."""
    revenue: dict[int, Decimal] = {}
    stmt = sa.select(DayPass.branch_id, DayPass.price).where(
        DayPass.branch_id.in_(branch_ids),
        DayPass.status.in_(PASS_SOLD_STATUSES),
        DayPass.sold_at >= start,
        DayPass.sold_at < end,
    )
    for bid, price in db.execute(stmt):
        revenue[bid] = revenue.get(bid, ZERO) + price
    return revenue


def _denied_scans(
    db: Session, start: datetime.datetime, end: datetime.datetime, branch_ids: list[int]
) -> dict[int, int]:
    """The refused scans in the window, counted by branch."""
    stmt = (
        sa.select(DeniedScan.branch_id, sa.func.count())
        .where(DeniedScan.branch_id.in_(branch_ids), DeniedScan.at >= start, DeniedScan.at < end)
        .group_by(DeniedScan.branch_id)
    )
    return {bid: count for bid, count in db.execute(stmt)}


def _branch_row(bid: int, visits: list[Visit], revenue: Decimal, denied: int) -> VisitsReportOut:
    members = [v for v in visits if v.member_id is not None]
    return VisitsReportOut(
        branch_id=bid,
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
    codes = dict(db.execute(sa.select(Branch.id, Branch.code).where(Branch.id.in_(list(by_branch)))).all())
    revenue = _pass_revenue(db, start, end, list(by_branch))
    denied = _denied_scans(db, start, end, list(by_branch))
    return [
        _branch_row(bid, by_branch[bid], revenue.get(bid, ZERO), denied.get(bid, 0))
        for bid in sorted(by_branch, key=lambda b: (codes[b], b))
    ]
