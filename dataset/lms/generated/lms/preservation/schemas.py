"""Request and response schemas of the preservation module.

The value sets (conditions, kinds, providers, priorities, statuses, outcomes) and the numeric limits live in
``lms.preservation.rules``; they are re-exported here for the API layer."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StrictInt, field_validator, model_validator

from lms.core.money import ZERO, Money
from lms.core.schemas import RequestModel
from lms.preservation.rules import (
    BUDGET_RANGE_MESSAGE,
    COST_RANGE_MESSAGE,
    MAX_BUDGET,
    MAX_COST,
    PRIORITY_NORMAL,
    Condition,
    JobKind,
    Outcome,
    Priority,
    Provider,
    check_supplier_rule,
)
from lms.preservation.rules import MAX_YEAR as MAX_YEAR
from lms.preservation.rules import MIN_YEAR as MIN_YEAR
from lms.preservation.rules import JobStatus as JobStatus

Note = Annotated[str, Field(max_length=500)]


def _check_cost(value: Decimal) -> Decimal:
    if not ZERO <= value <= MAX_COST:
        raise ValueError(COST_RANGE_MESSAGE)
    return value


def _check_budget(value: Decimal) -> Decimal:
    if not ZERO <= value <= MAX_BUDGET:
        raise ValueError(BUDGET_RANGE_MESSAGE)
    return value


CostValue = Annotated[Money, AfterValidator(_check_cost)]
BudgetValue = Annotated[Money, AfterValidator(_check_budget)]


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
    """Any subset of the fields; ``supplier_id`` may be ``null``.

    A field that is not sent has the default ``None`` and is left out of the update (the API reads only the sent
    fields). The fields other than ``supplier_id`` are declared without ``None``, so an explicit ``null`` is rejected
    like any other invalid value."""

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


# Names under which the API layer imports these classes.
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
