"""Member-side checks shared by lending and reservations (LIB-EQ-11, LIB-EQ-13, LIB-EQ-26)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import format_amount
from lms.equipment.accrual import overdue_open_loans
from lms.equipment.errors import error
from lms.equipment.models import EquipmentLoan, EquipmentReservation, EquipmentTraining, EquipmentType
from lms.equipment.rules import DEBT_BLOCK, EQUIPMENT_RULES
from lms.fines import service as fines
from lms.loans.models import Loan
from lms.members.models import Member


def open_loans_of(db: Session, member_id: int, type_id: int | None = None) -> int:
    stmt = sa.select(sa.func.count()).select_from(EquipmentLoan).where(
        EquipmentLoan.member_id == member_id, EquipmentLoan.status == "open"
    )
    if type_id is not None:
        stmt = stmt.where(EquipmentLoan.type_id == type_id)
    return db.scalar(stmt) or 0


def booked_count(db: Session, member_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(EquipmentReservation).where(
        EquipmentReservation.member_id == member_id, EquipmentReservation.status == "booked"
    )
    return db.scalar(stmt) or 0


def total_debt(db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    return fines.outstanding_fees(db, member_id) + fines.accrued_late_fees(db, member_id, now, holidays)


def has_overdue_book_loan(db: Session, member_id: int, today: datetime.date) -> bool:
    stmt = sa.select(Loan.id).where(Loan.member_id == member_id, Loan.status == "open", Loan.due_date < today)
    return db.scalar(stmt.limit(1)) is not None


def has_valid_training(db: Session, member_id: int, type_id: int, day: datetime.date) -> bool:
    """LIB-EQ-11."""
    stmt = sa.select(EquipmentTraining.id).where(
        EquipmentTraining.member_id == member_id,
        EquipmentTraining.type_id == type_id,
        EquipmentTraining.completed_on <= day,
        EquipmentTraining.valid_until >= day,
    )
    return db.scalar(stmt.limit(1)) is not None


def _check_debt(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], member: Member, message: str
) -> None:
    debt = total_debt(db, member.id, now, holidays)
    if debt >= DEBT_BLOCK:
        raise error("MEMBER_BLOCKED_BY_DEBT", message, total_debt=format_amount(debt))


def _check_training(
    db: Session, member: Member, equipment_type: EquipmentType, day: datetime.date
) -> None:
    if (
        equipment_type.requires_training
        and EQUIPMENT_RULES[member.membership_type].training_needed
        and not has_valid_training(db, member.id, equipment_type.id, day)
    ):
        raise error("TRAINING_REQUIRED", "The member needs a valid training for this equipment type")


def check_member_may_borrow(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    member: Member,
    equipment_type: EquipmentType,
) -> None:
    """Steps (4) to (11) of LIB-EQ-13."""
    today = now.date()
    if member.status == "passive":
        raise error("MEMBER_PASSIVE", "The member is passive")
    if today > member.valid_until:
        raise error("MEMBERSHIP_EXPIRED", "The membership has expired")
    if member.membership_type == "guest":
        raise error("EQUIPMENT_NOT_ALLOWED_FOR_TYPE", "Guests cannot borrow equipment")
    if overdue_open_loans(db, member.id, now) or has_overdue_book_loan(db, member.id, today):
        raise error("MEMBER_HAS_OVERDUE", "The member has an overdue loan")
    _check_debt(db, now, holidays, member, "The member's debt blocks lending")
    _check_training(db, member, equipment_type, today)
    rules = EQUIPMENT_RULES[member.membership_type]
    if open_loans_of(db, member.id) >= rules.open_loans:
        raise error("EQUIPMENT_LIMIT_REACHED", "The member has reached the equipment loan limit", limit=rules.open_loans)
    if open_loans_of(db, member.id, equipment_type.id) >= equipment_type.max_open_per_member:
        raise error(
            "TYPE_LIMIT_REACHED",
            "The member has reached the loan limit of this equipment type",
            limit=equipment_type.max_open_per_member,
        )


def check_member_may_reserve(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    member: Member,
    equipment_type: EquipmentType,
    starts_at: datetime.datetime,
    ends_at: datetime.datetime,
) -> None:
    """The member-related checks of LIB-EQ-26 that come after the branch and type checks."""
    if member.status == "passive":
        raise error("MEMBER_PASSIVE", "The member is passive")
    if ends_at.date() > member.valid_until:
        raise error("MEMBERSHIP_EXPIRED", "The membership is not valid at the end of the reservation")
    if member.membership_type == "guest":
        raise error("EQUIPMENT_NOT_ALLOWED_FOR_TYPE", "Guests cannot reserve equipment")
    _check_debt(db, now, holidays, member, "The member's debt blocks reservations")
    _check_training(db, member, equipment_type, starts_at.date())
