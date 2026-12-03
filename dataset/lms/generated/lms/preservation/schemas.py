"""Request and response schemas of the preservation package."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StrictInt, field_validator, model_validator

from lms.core.money import ZERO, Money, format_amount
from lms.core.schemas import RequestModel
from lms.preservation.rules import (
    MAX_BUDGET,
    MAX_COST,
    MAX_YEAR,
    MIN_YEAR,
    PRIORITY_NORMAL,
    Condition,
    JobKind,
    JobStatus,
    Outcome,
    Priority,
    Provider,
    check_supplier_rule,
)

__all__ = [
    "MAX_YEAR",
    "MIN_YEAR",
    "BudgetIn",
    "BudgetOut",
    "BudgetValue",
    "Condition",
    "CostValue",
    "InspectionIn",
    "InspectionOut",
    "JobCreateIn",
    "JobKind",
    "JobOut",
    "JobPatchIn",
    "JobStatus",
    "Outcome",
    "PreservationProcessOut",
    "PreservationReportOut",
    "Priority",
    "ProcessOut",
    "Provider",
    "RecoveryOut",
    "RecoveryPage",
    "RecoveryTotalsOut",
    "RepairSuggestionOut",
    "RepairSuggestionsOut",
    "ReturnIn",
    "ShipmentIn",
    "ShipmentOut",
    "SuggestionOut",
    "SuggestionsOut",
    "check_supplier_rule",
]

Note = Annotated[str, Field(max_length=500)]


def _in_range(upper: Decimal, message: str) -> AfterValidator:
    """A validator that accepts the money values from zero up to ``upper`` and fails with ``message`` otherwise."""

    def check(value: Decimal) -> Decimal:
        if not ZERO <= value <= upper:
            raise ValueError(message)
        return value

    return AfterValidator(check)


CostValue = Annotated[
    Money, _in_range(MAX_COST, f"the cost must be between {format_amount(ZERO)} and {format_amount(MAX_COST)}")
]
BudgetValue = Annotated[
    Money, _in_range(MAX_BUDGET, f"amount must be between {format_amount(ZERO)} and {format_amount(MAX_BUDGET)}")
]


# --- budgets -------------------------------------------------------------------------------


class BudgetIn(RequestModel):
    amount: BudgetValue


class BudgetOut(BaseModel):
    branch_id: int
    year: int
    amount: str
    committed: str
    spent: str
    available: str


# --- inspections ---------------------------------------------------------------------------


class InspectionIn(RequestModel):
    condition: Condition
    note: Note = ""


class InspectionOut(BaseModel):
    id: int
    copy_id: int
    condition: str
    note: str
    inspected_by: int
    inspected_at: str


# --- jobs ------------------------------------------------------------------------------------


class JobCreateIn(RequestModel):
    copy_id: StrictInt
    kind: JobKind
    provider: Provider
    supplier_id: StrictInt | None = None
    priority: Priority = PRIORITY_NORMAL
    estimated_cost: CostValue
    note: Note = ""

    @model_validator(mode="after")
    def _supplier(self) -> JobCreateIn:
        check_supplier_rule(self.provider, self.supplier_id)
        return self


class JobPatchIn(RequestModel):
    """Any subset of the fields. Only ``supplier_id`` may be ``null``; the other fields are validated as their
    plain types, so an explicit ``null`` is rejected, and an omitted field is not in ``model_fields_set``."""

    kind: JobKind = Field(default=None)
    provider: Provider = Field(default=None)
    supplier_id: StrictInt | None = None
    priority: Priority = Field(default=None)
    estimated_cost: CostValue = Field(default=None)
    note: Note = Field(default=None)


class ReturnIn(RequestModel):
    outcome: Outcome
    actual_cost: CostValue
    cost_note: Note = ""


class JobOut(BaseModel):
    id: int
    copy_id: int
    barcode: str
    book_title: str
    branch_id: int
    kind: str
    provider: str
    supplier_id: int | None
    priority: str
    estimated_cost: str
    actual_cost: str | None
    status: str
    outcome: str | None
    loan_id: int | None
    shipment_id: int | None
    note: str
    cost_note: str
    cost_overrun: bool
    requested_at: str
    approved_at: str | None
    sent_at: str | None
    returned_at: str | None
    due_back: str | None
    cancel_reason: str | None
    overdue_marked_at: str | None
    is_overdue: bool
    claim_amount: str | None


# --- shipments -------------------------------------------------------------------------------


class ShipmentIn(RequestModel):
    supplier_id: StrictInt
    job_ids: Annotated[list[StrictInt], Field(min_length=1, max_length=50)]

    @field_validator("job_ids")
    @classmethod
    def _distinct(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise ValueError("job_ids must be distinct")
        return value


class ShipmentOut(BaseModel):
    id: int
    code: str
    supplier_id: int
    branch_id: int
    job_ids: list[int]
    open_jobs: int
    sent_at: str


# --- processing, suggestions, reports ----------------------------------------------------------


class PreservationProcessOut(BaseModel):
    overdue: int
    newly_overdue: int
    expired_requests: int


class RepairSuggestionOut(BaseModel):
    copy_id: int
    barcode: str
    reason: str


class RepairSuggestionsOut(BaseModel):
    items: list[RepairSuggestionOut]


# The API layer imports the short names.
ProcessOut = PreservationProcessOut
SuggestionOut = RepairSuggestionOut
SuggestionsOut = RepairSuggestionsOut


class PreservationReportOut(BaseModel):
    branch_id: int
    budget: str | None
    committed: str
    spent: str
    jobs_returned: int
    repaired: int
    unrepairable: int
    lost: int
    average_days: str | None
    overdue_now: int


class RecoveryOut(BaseModel):
    job_id: int
    copy_id: int
    loan_id: int
    member_id: int
    damage_fee: str
    actual_cost: str
    difference: str


class RecoveryTotalsOut(BaseModel):
    damage_fees: str
    costs: str
    difference: str


class RecoveryPage(BaseModel):
    items: list[RecoveryOut]
    page: int
    page_size: int
    total: int
    totals: RecoveryTotalsOut
