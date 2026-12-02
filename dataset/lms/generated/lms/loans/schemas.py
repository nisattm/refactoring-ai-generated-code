"""Request and response schemas of module 5 (section 9)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Literal

from pydantic import BaseModel, StrictInt

from lms.core.errors import ValidationFailed
from lms.core.money import ZERO, Money, format_amount
from lms.core.schemas import RequestModel
from lms.loans.models import Loan
from lms.loans.service import current_late_fee, is_overdue

LoanStatus = Literal["open", "returned", "lost"]
ReturnCondition = Literal["good", "damaged"]


class _RuleCheckedIn(RequestModel):
    """A request body with cross-field rules.

    The rules live in :meth:`check`, which the API layer calls once right after
    the body was parsed. They are not pydantic validators on purpose: a failed
    rule is raised as ``ValidationFailed`` (not as a pydantic error) and only
    after the request passed authentication and authorisation.
    """

    def check(self) -> None:
        raise NotImplementedError


class LoanCreateIn(_RuleCheckedIn):
    member_id: StrictInt
    copy_id: StrictInt | None = None
    barcode: str | None = None

    def check(self) -> None:
        """LIB-LOAN-01: exactly one of ``copy_id`` and ``barcode``."""
        if (self.copy_id is None) == (self.barcode is None):
            raise ValidationFailed.single("copy_id", "exactly one of copy_id and barcode is required")
        if self.barcode is not None and not self.barcode:
            raise ValidationFailed.single("barcode", "barcode must not be empty")


class ReturnIn(_RuleCheckedIn):
    branch_id: StrictInt
    condition: ReturnCondition
    damage_fee: Money | None = None

    def check(self) -> None:
        """LIB-LOAN-11: ``damage_fee`` is required (> 0.00) for a damaged return and absent otherwise."""
        if self.condition == "good":
            if self.damage_fee is not None:
                raise ValidationFailed.single("damage_fee", "damage_fee must be absent when the condition is good")
        elif self.damage_fee is None or self.damage_fee <= ZERO:
            raise ValidationFailed.single(
                "damage_fee", "damage_fee greater than 0.00 is required when the condition is damaged"
            )


class LoanOut(BaseModel):
    id: int
    copy_id: int
    member_id: int
    branch_id: int
    loan_date: str
    due_date: str
    loan_period_days: int
    max_renewals: int
    daily_fee: str
    renewal_count: int
    status: str
    returned_on: str | None
    return_branch_id: int | None
    condition_on_return: str | None
    late_days: int | None
    created_by: int
    is_overdue: bool
    accrued_late_fee: str


def _iso(day: datetime.date | None) -> str | None:
    return day.isoformat() if day is not None else None


def loan_out(loan: Loan, today: datetime.date, holidays: Container[datetime.date]) -> LoanOut:
    """Format a loan; the rules (overdue, late fee) are computed in ``lms.loans.service``."""
    return LoanOut(
        id=loan.id,
        copy_id=loan.copy_id,
        member_id=loan.member_id,
        branch_id=loan.branch_id,
        loan_date=loan.loan_date.isoformat(),
        due_date=loan.due_date.isoformat(),
        loan_period_days=loan.loan_period_days,
        max_renewals=loan.max_renewals,
        daily_fee=format_amount(loan.daily_fee),
        renewal_count=loan.renewal_count,
        status=loan.status,
        returned_on=_iso(loan.returned_on),
        return_branch_id=loan.return_branch_id,
        condition_on_return=loan.condition_on_return,
        late_days=loan.late_days,
        created_by=loan.created_by,
        is_overdue=is_overdue(loan, today),
        accrued_late_fee=format_amount(current_late_fee(loan, today, holidays)),
    )
