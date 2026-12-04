"""Request and response schemas of the purchase suggestions."""

from __future__ import annotations

import functools
from decimal import Decimal
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StrictBool,
    StrictInt,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    create_model,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from lms.catalog.isbn import normalize_isbn
from lms.core.money import Money
from lms.core.schemas import RequestModel
from lms.suggestions import rules
from lms.suggestions.rules import MIN_YEAR, REJECT_REASONS, RejectReason, SuggestionStatus  # noqa: F401 (re-exports)


def _check_price(value: Decimal) -> Decimal:
    if not rules.MIN_PRICE <= value <= rules.MAX_PRICE:
        raise ValueError(f"estimated_price must be between {rules.MIN_PRICE} and {rules.MAX_PRICE}")
    return value


Title = Annotated[str, Field(min_length=1, max_length=300)]
AuthorText = Annotated[str, Field(max_length=200)]
Reason = Annotated[str, Field(max_length=500)]
Year = Annotated[StrictInt, Field(ge=MIN_YEAR)]
Quantity = Annotated[StrictInt, Field(ge=rules.MIN_QUANTITY, le=rules.MAX_QUANTITY)]
ReviewNote = Annotated[str, Field(max_length=500)]
EstimatedPrice = Annotated[Money, AfterValidator(_check_price)]

# The fields of the two patch bodies that may be left out but cannot be ``null``, with their types.
_NON_NULL_TYPES: dict[str, Any] = {
    "title": Title,
    "author_text": AuthorText,
    "reason": Reason,
    "branch_id": StrictInt,
    "quantity": Quantity,
    "estimated_price": EstimatedPrice,
    "review_note": ReviewNote,
}


@functools.cache
def _non_null_adapter(field: str) -> TypeAdapter[Any]:
    return TypeAdapter(_NON_NULL_TYPES[field])


class _NoNulls:
    """Rejects an explicit ``null`` for the fields of ``_NON_NULL_TYPES``, with the problem that the type of the
    field gives for ``null``. A field that is left out is not checked."""

    @field_validator(*_NON_NULL_TYPES, mode="before", check_fields=False)
    @classmethod
    def _reject_null(cls, value: Any, info: ValidationInfo) -> Any:
        if value is None:
            try:
                _non_null_adapter(str(info.field_name)).validate_python(None)
            except ValidationError as exc:
                problem = exc.errors()[0]
                raise PydanticCustomError(problem["type"], problem["msg"]) from None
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


class SuggestPatchIn(_NoNulls, _IsbnCheck, RequestModel):
    """Any subset of the fields. Only ``isbn`` and ``publication_year`` may be ``null``."""

    title: Title | None = None
    author_text: AuthorText | None = None
    isbn: str | None = None
    publication_year: Year | None = None
    reason: Reason | None = None
    branch_id: StrictInt | None = None


class SupportIn(RequestModel):
    reserve_on_arrival: StrictBool = True


class ApproveIn(RequestModel):
    book_id: StrictInt
    quantity: Quantity
    estimated_price: EstimatedPrice
    review_note: ReviewNote = ""


class ApprovalPatchIn(_NoNulls, RequestModel):
    """Any subset of the fields; none of them may be ``null``."""

    quantity: Quantity | None = None
    estimated_price: EstimatedPrice | None = None
    review_note: ReviewNote | None = None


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
    """Fields a reader must not see (the member of someone else's suggestion, ``mine`` and ``supported_by_me`` for
    staff) are left unset and dropped from the response."""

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


ProcessOut = SuggestionProcessOut  # the name the API layer imports


# One counter for each reject reason of ``rules.REJECT_REASONS``.
RejectedCountsOut = create_model("RejectedCountsOut", **{reason: (int, ...) for reason in REJECT_REASONS})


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
