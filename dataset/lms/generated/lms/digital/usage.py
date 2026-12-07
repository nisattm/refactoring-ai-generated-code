"""Member summary (LIB-DIG-36) and usage report (LIB-DIG-39)."""

from __future__ import annotations

import dataclasses
import datetime
from collections import defaultdict
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import ZERO, format_amount
from lms.digital import state
from lms.digital.models import DigitalHold, DigitalLicense, DigitalLoan, DigitalResource, DigitalSession
from lms.digital.schemas import DigitalSummaryOut, DigitalUsageOut


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> DigitalSummaryOut:
    waiting = state.count_rows(
        db, sa.select(DigitalHold.id).where(DigitalHold.member_id == member_id, DigitalHold.status == "waiting")
    )
    ready = state.count_rows(
        db, sa.select(DigitalHold.id).where(DigitalHold.member_id == member_id, DigitalHold.kept_clause(now))
    )
    return DigitalSummaryOut(
        open_loans=state.member_active_loans(db, member_id, now), waiting_holds=waiting, ready_holds=ready
    )


@dataclasses.dataclass
class _Counters:
    """The counts of one resource in the report period."""

    loans: int = 0
    renewals: int = 0
    holds_placed: int = 0
    holds_expired: int = 0
    sessions: int = 0


def _in_range(moment: datetime.datetime | None, first: datetime.date, last: datetime.date) -> bool:
    return moment is not None and first <= moment.date() <= last


def _count_loans(db: Session, first: datetime.date, last: datetime.date, counts: dict[int, _Counters]) -> None:
    for loan in db.scalars(sa.select(DigitalLoan)):
        counter = counts[loan.resource_id]
        if _in_range(loan.borrowed_at, first, last):
            counter.loans += 1
        if _in_range(loan.renewed_at, first, last):
            counter.renewals += 1


def _count_holds(db: Session, first: datetime.date, last: datetime.date, counts: dict[int, _Counters]) -> None:
    for hold in db.scalars(sa.select(DigitalHold)):
        counter = counts[hold.resource_id]
        if _in_range(hold.created_at, first, last):
            counter.holds_placed += 1
        if hold.status == "expired" and _in_range(hold.closed_at, first, last):
            counter.holds_expired += 1


def _count_sessions(db: Session, first: datetime.date, last: datetime.date, counts: dict[int, _Counters]) -> None:
    for session in db.scalars(sa.select(DigitalSession)):
        if _in_range(session.started_at, first, last):
            counts[session.resource_id].sessions += 1


def _license_cost(db: Session, first: datetime.date, last: datetime.date) -> dict[int, Decimal]:
    """The cost of the licenses that start in the period, by resource."""
    cost: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for lic in db.scalars(sa.select(DigitalLicense)):
        if first <= lic.starts_on <= last:
            cost[lic.resource_id] += lic.cost
    return cost


def digital_usage(
    db: Session, first: datetime.date, last: datetime.date, *, kind: str | None = None
) -> list[DigitalUsageOut]:
    """One item per resource, ordered by title then id."""
    counts: dict[int, _Counters] = defaultdict(_Counters)
    _count_loans(db, first, last, counts)
    _count_holds(db, first, last, counts)
    _count_sessions(db, first, last, counts)
    cost = _license_cost(db, first, last)

    stmt = sa.select(DigitalResource).order_by(DigitalResource.title_key, DigitalResource.id)
    if kind is not None:
        stmt = stmt.where(DigitalResource.kind == kind)
    items = []
    for resource in db.scalars(stmt):
        counter = counts[resource.id]
        items.append(
            DigitalUsageOut(
                resource_id=resource.id,
                kind=resource.kind,
                title=resource.title,
                loans=counter.loans,
                renewals=counter.renewals,
                holds_placed=counter.holds_placed,
                holds_expired=counter.holds_expired,
                sessions=counter.sessions,
                license_cost=format_amount(cost[resource.id]),
            )
        )
    return items
