"""Member checks before an incoming request is created or collected (LIB-ILL-06, LIB-ILL-13)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.fines import service as fines
from lms.fines.schemas import BLOCKING_DEBT
from lms.ill.accrual import request_overdue_clause
from lms.ill.models import IllRequest
from lms.loans.models import Loan
from lms.members.models import Member


def _total_debt(db: Session, member: Member, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    return fines.outstanding_fees(db, member.id) + fines.accrued_late_fees(db, member.id, now, holidays)


def check_standing(member: Member, today: datetime.date) -> None:
    """LIB-ILL-06 checks (1) and (2)."""
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")


def check_debt_and_overdue(
    db: Session, member: Member, now: datetime.datetime, holidays: Container[datetime.date]
) -> None:
    """LIB-ILL-06 checks (4) and (5)."""
    debt = _total_debt(db, member, now, holidays)
    if debt >= BLOCKING_DEBT:
        raise Conflict(
            "The member's debt is too high", code="MEMBER_BLOCKED_BY_DEBT", details={"total_debt": format_amount(debt)}
        )
    today = now.date()
    overdue_loan = db.scalar(
        sa.select(Loan.id).where(Loan.member_id == member.id, Loan.status == "open", Loan.due_date < today).limit(1)
    )
    overdue_request = db.scalar(
        sa.select(IllRequest.id).where(IllRequest.member_id == member.id, request_overdue_clause(today)).limit(1)
    )
    if overdue_loan is not None or overdue_request is not None:
        raise Conflict("The member has an overdue loan", code="MEMBER_HAS_OVERDUE")
