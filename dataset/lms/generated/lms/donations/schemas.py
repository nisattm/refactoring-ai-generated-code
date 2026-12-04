"""Request and response schemas of donations: donors, offers, review, receiving, receipts and reports."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StrictInt,
    ValidationInfo,
    create_model,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticKnownError

from lms.catalog.isbn import normalize_isbn
from lms.catalog.schemas import check_barcode
from lms.core.money import Money
from lms.core.schemas import RequestModel
from lms.donations.rules import (
    CONDITIONS,
    DECISION_ACCEPTED,
    DECLINE_REASONS,
    DONATION_STATUSES,
    DONOR_KINDS,
    MAX_ESTIMATED,
    MAX_ITEM_QUANTITY,
    MAX_ITEMS,
    MAX_NOTE_LENGTH,
    MAX_TOTAL_QUANTITY,
    MIN_ESTIMATED,
    MIN_PUBLICATION_YEAR,
    REVIEW_DECISIONS,
)
from lms.members.schemas import check_email, check_phone

DonorKind = Literal[*DONOR_KINDS]
DonationStatus = Literal[*DONATION_STATUSES]
Condition = Literal[*CONDITIONS]
DeclineReason = Literal[*DECLINE_REASONS]
ReviewDecision = Literal[*REVIEW_DECISIONS]

DonorName = Annotated[str, Field(min_length=1, max_length=200)]
Note = Annotated[str, Field(max_length=MAX_NOTE_LENGTH)]

# The problem a patch field gets when it is sent as ``null`` although null is not allowed for it: the same
# problem as for a value of the wrong type.
_NULL_ERROR_TYPES = {
    "name": "string_type",
    "note": "string_type",
    "anonymous": "bool_type",
    "is_active": "bool_type",
    "branch_id": "int_type",
    "items": "list_type",
}


def _reject_null(value: Any, info: ValidationInfo) -> Any:
    if value is None:
        raise PydanticKnownError(_NULL_ERROR_TYPES[info.field_name])  # type: ignore[arg-type]
    return value


# --- donors -------------------------------------------------------------------------------


class _DonorChecks:
    @field_validator("email", check_fields=False)
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        return None if value is None else check_email(value)

    @field_validator("phone", check_fields=False)
    @classmethod
    def _phone(cls, value: str | None) -> str | None:
        return check_phone(value)


class DonorCreateIn(_DonorChecks, RequestModel):
    kind: DonorKind
    name: DonorName
    email: str | None = None
    phone: str | None = None
    member_id: StrictInt | None = None
    anonymous: bool = False


class DonorPatchIn(_DonorChecks, RequestModel):
    """Any subset of the fields; ``email`` and ``phone`` may be ``null``, the other fields must not be."""

    name: DonorName | None = None
    email: str | None = None
    phone: str | None = None
    anonymous: bool | None = None
    is_active: bool | None = None

    @field_validator("name", "anonymous", "is_active")
    @classmethod
    def _not_null(cls, value: Any, info: ValidationInfo) -> Any:
        return _reject_null(value, info)


class MergeIn(RequestModel):
    into_donor_id: StrictInt


class DonorOut(BaseModel):
    id: int
    kind: str
    name: str
    email: str | None
    phone: str | None
    member_id: int | None
    anonymous: bool
    is_active: bool
    merged_into_id: int | None
    created_at: str
    level: str
    value_this_year: str


class DonorYearOut(BaseModel):
    year: int
    value: str
    level: str


YearOut = DonorYearOut


class HistoryOut(BaseModel):
    donor_id: int
    donations: int
    open_donations: int
    copies_received: int
    value_received: str
    first_received_on: str | None
    last_received_on: str | None
    years: list[DonorYearOut]


class WallDonorOut(BaseModel):
    name: str
    level: str


class WallOut(BaseModel):
    year: int
    donors: list[WallDonorOut]
    anonymous_count: int


# --- offers ---------------------------------------------------------------------------------


class ItemIn(RequestModel):
    title: Annotated[str, Field(min_length=1, max_length=300)]
    author_text: Annotated[str, Field(max_length=200)] = ""
    isbn: str | None = None
    publication_year: Annotated[StrictInt, Field(ge=MIN_PUBLICATION_YEAR)]
    condition: Condition
    quantity: Annotated[StrictInt, Field(ge=1, le=MAX_ITEM_QUANTITY)]

    @field_validator("isbn")
    @classmethod
    def _isbn(cls, value: str | None) -> str | None:
        return None if value is None else normalize_isbn(value)


def _check_items(items: list[ItemIn]) -> list[ItemIn]:
    isbns = [i.isbn for i in items if i.isbn is not None]
    if len(set(isbns)) != len(isbns):
        raise ValueError("two items must not have the same ISBN")
    if sum(i.quantity for i in items) > MAX_TOTAL_QUANTITY:
        raise ValueError(f"the total quantity must be at most {MAX_TOTAL_QUANTITY}")
    return items


Items = Annotated[list[ItemIn], Field(min_length=1, max_length=MAX_ITEMS), AfterValidator(_check_items)]


class DonationCreateIn(RequestModel):
    donor_id: StrictInt | None = None
    branch_id: StrictInt
    note: Note = ""
    items: Items


class DonationPatchIn(RequestModel):
    """Any subset of the fields; none of them may be ``null``."""

    branch_id: StrictInt | None = None
    note: Note | None = None
    items: Items | None = None

    @field_validator("branch_id", "note", "items")
    @classmethod
    def _not_null(cls, value: Any, info: ValidationInfo) -> Any:
        return _reject_null(value, info)


class DonationItemOut(BaseModel):
    id: int
    title: str
    author_text: str
    isbn: str | None
    publication_year: int
    condition: str
    quantity: int
    decision: str
    decline_reason: str | None
    book_id: int | None
    accepted_quantity: int | None
    estimated_value: str | None
    received_quantity: int


ItemOut = DonationItemOut


class DonationOut(BaseModel):
    id: int
    donor_id: int
    branch_id: int
    status: str
    note: str
    items: list[DonationItemOut]
    items_count: int
    copies_offered: int
    offered_at: str
    reviewed_at: str | None
    received_at: str | None
    expected_by: str | None
    cancel_reason: str | None
    receipt_no: str | None


# --- review -----------------------------------------------------------------------------------


class SuggestionOut(BaseModel):
    item_id: int
    decision: str | None
    decline_reason: str | None
    book_id: int | None


class SuggestionsOut(BaseModel):
    items: list[SuggestionOut]


def _check_accepted(entry: ReviewItemIn) -> None:
    book_id, quantity, value = entry.book_id, entry.accepted_quantity, entry.estimated_value
    if book_id is None or quantity is None or value is None:
        raise ValueError("an accepted item needs book_id, accepted_quantity and estimated_value")
    if entry.decline_reason is not None:
        raise ValueError("an accepted item must not have a decline_reason")
    if not MIN_ESTIMATED <= value <= MAX_ESTIMATED:
        raise ValueError(f"estimated_value must be between {MIN_ESTIMATED} and {MAX_ESTIMATED}")


def _check_declined(entry: ReviewItemIn) -> None:
    if entry.decline_reason is None:
        raise ValueError("a declined item needs a decline_reason")
    if any(v is not None for v in (entry.book_id, entry.accepted_quantity, entry.estimated_value)):
        raise ValueError("a declined item must not have book_id, accepted_quantity or estimated_value")


class ReviewItemIn(RequestModel):
    item_id: StrictInt
    decision: ReviewDecision
    decline_reason: DeclineReason | None = None
    book_id: StrictInt | None = None
    accepted_quantity: Annotated[StrictInt, Field(ge=1)] | None = None
    estimated_value: Money | None = None

    @model_validator(mode="after")
    def _by_decision(self) -> ReviewItemIn:
        if self.decision == DECISION_ACCEPTED:
            _check_accepted(self)
        else:
            _check_declined(self)
        return self


class ReviewIn(RequestModel):
    items: Annotated[list[ReviewItemIn], Field(min_length=1)]


# --- receiving -----------------------------------------------------------------------------------


class ReceiveItemIn(RequestModel):
    item_id: StrictInt
    barcodes: Annotated[list[str], Field(min_length=1)]

    @field_validator("barcodes")
    @classmethod
    def _barcodes(cls, value: list[str]) -> list[str]:
        return [check_barcode(v) for v in value]


class ReceiveIn(RequestModel):
    items: Annotated[list[ReceiveItemIn], Field(min_length=1)]

    @field_validator("items")
    @classmethod
    def _unique(cls, value: list[ReceiveItemIn]) -> list[ReceiveItemIn]:
        ids = [i.item_id for i in value]
        if len(set(ids)) != len(ids):
            raise ValueError("an item_id must not be repeated")
        return value


class ReceiptDonorOut(BaseModel):
    id: int
    name: str
    kind: str


class ReceiptLineOut(BaseModel):
    item_id: int
    title: str
    copies: int
    value_per_copy: str
    value: str


class ReceiptOut(BaseModel):
    receipt_no: str | None
    donor: ReceiptDonorOut
    branch_id: int
    first_received_on: str | None
    last_received_on: str | None
    lines: list[ReceiptLineOut]
    total_copies: int
    total_value: str


class DonationProcessOut(BaseModel):
    expired: int


ProcessOut = DonationProcessOut


# --- reports ------------------------------------------------------------------------------------

#: The number of declined items per decline reason: one integer field for each reason.
DeclinedOut = create_model("DeclinedOut", __module__=__name__, **{reason: (int, ...) for reason in DECLINE_REASONS})


class DonationReportOut(BaseModel):
    branch_id: int
    donations: int
    copies_offered: int
    copies_accepted: int
    copies_received: int
    value_received: str
    declined: DeclinedOut  # type: ignore[valid-type]


class DonorReportOut(BaseModel):
    donor_id: int
    name: str
    kind: str
    value: str
    level: str
    copies: int
