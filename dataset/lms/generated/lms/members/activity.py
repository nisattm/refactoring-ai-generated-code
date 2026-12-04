"""Member activity figures and borrowing eligibility (LIB-MEM-12)."""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import ZERO
from lms.courses.accrual import count_overdue as count_overdue_reserve
from lms.equipment.accrual import count_overdue as count_overdue_equipment
from lms.fines import service as fines
from lms.fines.schemas import BLOCKING_DEBT
from lms.ill.accrual import count_overdue as count_overdue_ill
from lms.loans.models import Loan
from lms.members.models import Member
from lms.members.types import MEMBERSHIP_TYPES
from lms.reservations import service as reservations


@dataclasses.dataclass(frozen=True)
class MemberActivity:
    """Loan, reservation and fee figures of a member, supplied by modules 5 to 7."""

    open_loans: int = 0
    overdue_loans: int = 0
    overdue_equipment_loans: int = 0
    overdue_ill_requests: int = 0
    overdue_reserve_loans: int = 0
    active_reservations: int = 0
    outstanding_fees: Decimal = ZERO
    accrued_late_fees: Decimal = ZERO

    @property
    def has_overdue_items(self) -> bool:
        """LIB-EQ-14, LIB-ILL-34, LIB-CRS-37: an overdue item of any kind."""
        return bool(
            self.overdue_loans
            or self.overdue_equipment_loans
            or self.overdue_ill_requests
            or self.overdue_reserve_loans
        )

    @property
    def total_debt(self) -> Decimal:
        return self.outstanding_fees + self.accrued_late_fees


def member_activity(
    db: Session, member: Member, now: datetime.datetime, holidays: Container[datetime.date]
) -> MemberActivity:
    today = now.date()
    open_loans = db.scalars(sa.select(Loan).where(Loan.member_id == member.id, Loan.status == "open")).all()
    return MemberActivity(
        open_loans=len(open_loans),
        overdue_loans=sum(1 for loan in open_loans if today > loan.due_date),
        overdue_equipment_loans=count_overdue_equipment(db, member.id, now),
        overdue_ill_requests=count_overdue_ill(db, member.id, today),
        overdue_reserve_loans=count_overdue_reserve(db, member.id, now),
        active_reservations=reservations.count_active(db, member.id),
        outstanding_fees=fines.outstanding_fees(db, member.id),
        accrued_late_fees=fines.accrued_late_fees(db, member.id, now, holidays),
    )


def borrowing_blockers(member: Member, activity: MemberActivity, today: datetime.date) -> list[str]:
    """LIB-MEM-12: the codes of LIB-LOAN-05 steps 1 to 5 that currently apply, in order."""
    reasons: list[str] = []
    if member.status == "passive":
        reasons.append("MEMBER_PASSIVE")
    if today > member.valid_until:
        reasons.append("MEMBERSHIP_EXPIRED")
    if activity.has_overdue_items:
        reasons.append("MEMBER_HAS_OVERDUE")
    if activity.total_debt >= BLOCKING_DEBT:
        reasons.append("MEMBER_BLOCKED_BY_DEBT")
    if activity.open_loans >= MEMBERSHIP_TYPES[member.membership_type].loan_limit:
        reasons.append("LOAN_LIMIT_REACHED")
    return reasons
