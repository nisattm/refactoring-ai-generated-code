"""Usage report (LIB-EQ-40), the equipment figures of the member summary (LIB-EQ-37) and the effects of
member deactivation (LIB-EQ-35)."""

from __future__ import annotations

import dataclasses
import datetime
from collections import defaultdict
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import ZERO, format_amount
from lms.equipment import lending, reservations
from lms.equipment.accrual import count_overdue
from lms.equipment.models import EquipmentLoan, EquipmentReservation, EquipmentType
from lms.equipment.schemas import EquipmentSummaryOut, EquipmentUsageOut
from lms.fines.models import Fee


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> EquipmentSummaryOut:
    return EquipmentSummaryOut(
        open_loans=lending.open_loans_of(db, member_id),
        overdue_loans=count_overdue(db, member_id, now),
        booked_reservations=reservations.booked_count(db, member_id),
    )


def has_open_loan(db: Session, member_id: int) -> bool:
    """LIB-EQ-35."""
    stmt = sa.select(EquipmentLoan.id).where(EquipmentLoan.member_id == member_id, EquipmentLoan.status == "open")
    return db.scalar(stmt.limit(1)) is not None


@dataclasses.dataclass
class _TypeCounters:
    """The figures of one equipment type in the usage report."""

    loans: int = 0
    late_returns: int = 0
    late_hours: int = 0
    damaged_returns: int = 0
    lost: int = 0
    reservations: int = 0
    expired_reservations: int = 0


def _in_range(moment: datetime.datetime | None, first: datetime.date, last: datetime.date) -> bool:
    return moment is not None and first <= moment.date() <= last


def _count_loans(
    db: Session,
    first: datetime.date,
    last: datetime.date,
    branch_id: int | None,
    counters: defaultdict[int, _TypeCounters],
) -> dict[int, int]:
    """Count the loans into ``counters``; returns the type id of every loan by loan id."""
    stmt = sa.select(EquipmentLoan)
    if branch_id is not None:
        stmt = stmt.where(EquipmentLoan.branch_id == branch_id)
    loan_type: dict[int, int] = {}
    for loan in db.scalars(stmt):
        loan_type[loan.id] = loan.type_id
        c = counters[loan.type_id]
        if _in_range(loan.loaned_at, first, last):
            c.loans += 1
        if loan.status == "returned" and _in_range(loan.returned_at, first, last):
            if (loan.late_hours or 0) > 0:
                c.late_returns += 1
                c.late_hours += loan.late_hours or 0
            if loan.return_condition == "damaged":
                c.damaged_returns += 1
        if loan.status == "lost" and _in_range(loan.closed_at, first, last):
            c.lost += 1
    return loan_type


def _count_reservations(
    db: Session,
    first: datetime.date,
    last: datetime.date,
    branch_id: int | None,
    counters: defaultdict[int, _TypeCounters],
) -> None:
    stmt = sa.select(EquipmentReservation)
    if branch_id is not None:
        stmt = stmt.where(EquipmentReservation.branch_id == branch_id)
    for reservation in db.scalars(stmt):
        if _in_range(reservation.starts_at, first, last):
            c = counters[reservation.type_id]
            c.reservations += 1
            if reservation.status == "expired":
                c.expired_reservations += 1


def _fees_by_type(
    db: Session, first: datetime.date, last: datetime.date, loan_type: dict[int, int]
) -> dict[int, Decimal]:
    """The sum of the fees created in the range, by the type of their loan."""
    fees: dict[int, Decimal] = defaultdict(lambda: ZERO)
    stmt = sa.select(Fee).where(Fee.equipment_loan_id.is_not(None), Fee.created_on >= first, Fee.created_on <= last)
    for fee in db.scalars(stmt):
        if fee.equipment_loan_id is None:
            continue
        type_id = loan_type.get(fee.equipment_loan_id)
        if type_id is not None:
            fees[type_id] += fee.amount
    return fees


def equipment_usage(
    db: Session, first: datetime.date, last: datetime.date, *, branch_id: int | None = None
) -> list[EquipmentUsageOut]:
    """One item per type, ordered by code."""
    counters: defaultdict[int, _TypeCounters] = defaultdict(_TypeCounters)
    loan_type = _count_loans(db, first, last, branch_id, counters)
    _count_reservations(db, first, last, branch_id, counters)
    fees = _fees_by_type(db, first, last, loan_type)

    items = []
    for equipment_type in db.scalars(sa.select(EquipmentType).order_by(EquipmentType.code, EquipmentType.id)):
        c = counters[equipment_type.id]
        items.append(
            EquipmentUsageOut(
                type_id=equipment_type.id,
                type_code=equipment_type.code,
                loans=c.loans,
                late_returns=c.late_returns,
                late_hours=c.late_hours,
                damaged_returns=c.damaged_returns,
                lost=c.lost,
                reservations=c.reservations,
                expired_reservations=c.expired_reservations,
                fees_created=format_amount(fees[equipment_type.id]),
            )
        )
    return items
