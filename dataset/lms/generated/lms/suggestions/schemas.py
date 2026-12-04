"""Request and response schemas of purchase suggestions."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from lms.catalog.isbn import normalize_isbn
from lms.core.money import Money
from lms.core.schemas import RequestModel
from lms.suggestions import rules
from lms.suggestions.rules import (  # noqa: F401  (REJECT_REASONS and SuggestionStatus stay importable from here)
    MAX_PRICE,
    MIN_PRICE,
    MIN_YEAR,
    REJECT_REASONS,
    RejectReason,
    SuggestionStatus,
)

_T = TypeVar("_T")

Title = Annotated[str, Field(min_length=1, max_length=300)]
AuthorText = Annotated[str, Field(max_length=200)]
Reason = Annotated[str, Field(max_length=500)]
Year = Annotated[StrictInt, Field(ge=MIN_YEAR)]
Quantity = Annotated[StrictInt, Field(ge=rules.MIN_QUANTITY, le=rules.MAX_QUANTITY)]
ReviewNote = Annotated[str, Field(max_length=500)]


def _check_price(value: Decimal) -> Decimal:
    if not MIN_PRICE <= value <= MAX_PRICE:
        raise ValueError(f"estimated_price must be between {MIN_PRICE} and {MAX_PRICE}")
    return value


EstimatedPrice = Annotated[Money, AfterValidator(_check_price)]


def _reject_null(value: _T | None) -> _T:
    """Validator of the fields of a patch that may be left out but cannot be ``null``."""
    if value is None:
        raise PydanticCustomError("null_not_allowed", "value must not be null")
    return value


class _IsbnCheck:
    @field_validator("isbn", check_fields=False)
    @classmethod
    def _isbn(cls, value: str | None) -> str | None:
        return None if value is None else normalize_isbn(value)


class SuggestIn(_IsbnCheck, RequestModel):
    member_id: StrictInt | None = None
    title: Title
    author_text: AuthorText = ""
    isbn: str | None = None
    publication_year: Year | None = None
    reason: Reason = ""
    branch_id: StrictInt


class SuggestPatchIn(_IsbnCheck, RequestModel):
    """Any subset of the fields. Only ``isbn`` and ``publication_year`` may be ``null``."""

    title: Title | None = None
    author_text: AuthorText | None = None
    isbn: str | None = None
    publication_year: Year | None = None
    reason: Reason | None = None
    branch_id: StrictInt | None = None

    @field_validator("title", "author_text", "reason", "branch_id")
    @classmethod
    def _not_null(cls, value: _T | None) -> _T:
        return _reject_null(value)


class SupportIn(RequestModel):
    reserve_on_arrival: StrictBool = True


class ApproveIn(RequestModel):
    book_id: StrictInt
    quantity: Quantity
    estimated_price: EstimatedPrice
    review_note: ReviewNote = ""


class ApprovalPatchIn(RequestModel):
    """Any subset of the fields; none of them may be ``null``."""

    quantity: Quantity | None = None
    estimated_price: EstimatedPrice | None = None
    review_note: ReviewNote | None = None

    @field_validator("quantity", "estimated_price", "review_note")
    @classmethod
    def _not_null(cls, value: _T | None) -> _T:
        return _reject_null(value)


class RejectIn(RequestModel):
    reject_reason: RejectReason
    review_note: ReviewNote = ""
    book_id: StrictInt | None = None


class MergeIn(RequestModel):
    into_suggestion_id: StrictInt


class OrderIn(RequestModel):
    supplier_id: StrictInt
    branch_id: StrictInt
    suggestion_ids: Annotated[list[StrictInt], Field(min_length=1, max_length=50)]

    @model_validator(mode="after")
    def _distinct(self) -> OrderIn:
        if len(set(self.suggestion_ids)) != len(self.suggestion_ids):
            raise ValueError("suggestion_ids must be distinct")
        return self


class SuggestionOut(BaseModel):
    """Fields a reader must not see (``member_id`` of other members, ``mine`` and ``supported_by_me`` for staff) are
    left unset and dropped from the response."""

    id: int
    member_id: int | None = None
    title: str
    author_text: str
    isbn: str | None
    publication_year: int | None
    reason: str
    branch_id: int
    status: str
    reject_reason: str | None
    review_note: str
    book_id: int | None
    quantity: int | None
    estimated_price: str | None
    purchase_order_id: int | None
    merged_into_id: int | None
    withdraw_reason: str | None
    submitted_at: str
    reviewed_at: str | None
    ordered_at: str | None
    available_at: str | None
    score: int
    supporters: int
    supported_by_me: bool | None = None
    mine: bool | None = None


class SupporterOut(BaseModel):
    member_id: int
    full_name: str
    membership_type: str
    reserve_on_arrival: bool
    created_at: str


class MemberSuggestionsOut(BaseModel):
    own: list[SuggestionOut]
    supported: list[SuggestionOut]


class SuggestionProcessOut(BaseModel):
    expired_submitted: int
    expired_approved: int


ProcessOut = SuggestionProcessOut


class RejectedCountsOut(BaseModel):
    """One count for each of ``rules.REJECT_REASONS``, in that order."""

    already_owned: int
    out_of_scope: int
    too_expensive: int
    not_available: int
    other: int


class TopOut(BaseModel):
    suggestion_id: int
    title: str
    score: int


class SuggestionReportOut(BaseModel):
    submitted: int
    approved: int
    rejected: RejectedCountsOut
    ordered: int
    available: int
    withdrawn: int
    merged: int
    expired: int
    average_days_to_available: str | None
    top: list[TopOut]


class SuggestionSummaryOut(BaseModel):
    open: int
    supported: int
    available_this_year: int
