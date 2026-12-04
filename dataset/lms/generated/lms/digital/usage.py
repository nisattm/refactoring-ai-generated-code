"""Member summary (LIB-DIG-36) and usage report (LIB-DIG-39)."""

from __future__ import annotations

import dataclasses
import datetime
from collections import defaultdict
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import InstrumentedAttribute, Session

from lms.core.clock import LOCAL_TZ
from lms.core.money import ZERO, format_amount
from lms.digital import state
from lms.digital.models import DigitalHold, DigitalLicense, DigitalLoan, DigitalResource, DigitalSession
from lms.digital.rules import HOLD_EXPIRED
from lms.digital.schemas import DigitalSummaryOut, DigitalUsageOut


@dataclasses.dataclass
class _ResourceUsage:
    """What one resource used in the date range."""

    loans: int = 0
    renewals: int = 0
    holds_placed: int = 0
    holds_expired: int = 0
    sessions: int = 0
    license_cost: Decimal = ZERO


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> DigitalSummaryOut:
    return DigitalSummaryOut(
        open_loans=state.member_active_loans(db, member_id, now),
        waiting_holds=state.member_waiting_count(db, member_id),
        ready_holds=state.member_ready_count(db, member_id, now),
    )


def _in_range(
    column: InstrumentedAttribute[datetime.datetime | None], first: datetime.date, last: datetime.date
) -> sa.ColumnElement[bool]:
    """The date-time ``column`` falls on a local day from ``first`` to ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last, datetime.time.max, LOCAL_TZ)
    return sa.and_(column >= start, column <= end)


def _count_by_resource(
    db: Session,
    resource_id: InstrumentedAttribute[int],
    moment: InstrumentedAttribute[datetime.datetime | None],
    first: datetime.date,
    last: datetime.date,
    *conditions: sa.ColumnElement[bool],
) -> dict[int, int]:
    """For each resource the rows whose ``moment`` is in the range and that meet ``conditions``."""
    stmt = (
        sa.select(resource_id, sa.func.count())
        .where(_in_range(moment, first, last), *conditions)
        .group_by(resource_id)
    )
    return {rid: count for rid, count in db.execute(stmt)}


def _count_loans(
    db: Session, first: datetime.date, last: datetime.date, usage: defaultdict[int, _ResourceUsage]
) -> None:
    for rid, count in _count_by_resource(db, DigitalLoan.resource_id, DigitalLoan.borrowed_at, first, last).items():
        usage[rid].loans = count
    for rid, count in _count_by_resource(db, DigitalLoan.resource_id, DigitalLoan.renewed_at, first, last).items():
        usage[rid].renewals = count


def _count_holds(
    db: Session, first: datetime.date, last: datetime.date, usage: defaultdict[int, _ResourceUsage]
) -> None:
    for rid, count in _count_by_resource(db, DigitalHold.resource_id, DigitalHold.created_at, first, last).items():
        usage[rid].holds_placed = count
    expired = _count_by_resource(
        db, DigitalHold.resource_id, DigitalHold.closed_at, first, last, DigitalHold.status == HOLD_EXPIRED
    )
    for rid, count in expired.items():
        usage[rid].holds_expired = count


def _count_sessions(
    db: Session, first: datetime.date, last: datetime.date, usage: defaultdict[int, _ResourceUsage]
) -> None:
    for rid, count in _count_by_resource(
        db, DigitalSession.resource_id, DigitalSession.started_at, first, last
    ).items():
        usage[rid].sessions = count


def _license_costs(
    db: Session, first: datetime.date, last: datetime.date, usage: defaultdict[int, _ResourceUsage]
) -> None:
    """Add up the cost of the licenses that start in the range."""
    stmt = sa.select(DigitalLicense.resource_id, DigitalLicense.cost).where(
        DigitalLicense.starts_on.between(first, last)
    )
    for rid, cost in db.execute(stmt):
        usage[rid].license_cost += cost


def digital_usage(
    db: Session, first: datetime.date, last: datetime.date, *, kind: str | None = None
) -> list[DigitalUsageOut]:
    """One item per resource, ordered by title then id."""
    usage: defaultdict[int, _ResourceUsage] = defaultdict(_ResourceUsage)
    _count_loans(db, first, last, usage)
    _count_holds(db, first, last, usage)
    _count_sessions(db, first, last, usage)
    _license_costs(db, first, last, usage)

    stmt = sa.select(DigitalResource).order_by(DigitalResource.title_key, DigitalResource.id)
    if kind is not None:
        stmt = stmt.where(DigitalResource.kind == kind)
    items = []
    for resource in db.scalars(stmt):
        used = usage[resource.id]
        items.append(
            DigitalUsageOut(
                resource_id=resource.id,
                kind=resource.kind,
                title=resource.title,
                loans=used.loans,
                renewals=used.renewals,
                holds_placed=used.holds_placed,
                holds_expired=used.holds_expired,
                sessions=used.sessions,
                license_cost=format_amount(used.license_cost),
            )
        )
    return items
