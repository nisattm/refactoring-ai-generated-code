"""Borrowing eligibility of a member (LIB-MEM-12)."""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import ZERO
from lms.fines import service as fines
from lms.fines.schemas import BLOCKING_DEBT
from lms.loans.models import Loan
from lms.members.models import Member
from lms.members.types import MEMBERSHIP_TYPES
from lms.reservations import service as reservations


@dataclasses.dataclass(frozen=True)
class MemberActivity:
    """Loan, reservation and fee figures of a member, supplied by modules 5 to 7."""

    open_loans: int = 0
    overdue_loans: int = 0
    active_reservations: int = 0
    outstanding_fees: Decimal = ZERO
    accrued_late_fees: Decimal = ZERO


def has_open_loans(db: Session, member_id: int) -> bool:
    stmt = sa.select(Loan.id).where(Loan.member_id == member_id, Loan.status == "open").limit(1)
    return db.scalar(stmt) is not None


def member_activity(
    db: Session, member: Member, today: datetime.date, holidays: Container[datetime.date]
) -> MemberActivity:
    open_loans = db.scalars(sa.select(Loan).where(Loan.member_id == member.id, Loan.status == "open")).all()
    return MemberActivity(
        open_loans=len(open_loans),
        overdue_loans=sum(1 for loan in open_loans if today > loan.due_date),
        active_reservations=reservations.count_active(db, member.id),
        outstanding_fees=fines.outstanding_fees(db, member.id),
        accrued_late_fees=fines.accrued_late_fees(db, member.id, today, holidays),
    )


def borrowing_blockers(member: Member, activity: MemberActivity, today: datetime.date) -> list[str]:
    """LIB-MEM-12: the codes of LIB-LOAN-05 steps 1 to 5 that currently apply, in order."""
    reasons: list[str] = []
    if member.status == "passive":
        reasons.append("MEMBER_PASSIVE")
    if today > member.valid_until:
        reasons.append("MEMBERSHIP_EXPIRED")
    if activity.overdue_loans > 0:
        reasons.append("MEMBER_HAS_OVERDUE")
    if activity.outstanding_fees + activity.accrued_late_fees >= BLOCKING_DEBT:
        reasons.append("MEMBER_BLOCKED_BY_DEBT")
    if activity.open_loans >= MEMBERSHIP_TYPES[member.membership_type].loan_limit:
        reasons.append("LOAN_LIMIT_REACHED")
    return reasons
