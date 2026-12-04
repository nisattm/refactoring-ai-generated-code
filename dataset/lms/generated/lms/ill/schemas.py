"""Request and response schemas of interlibrary loans (section 26)."""

from __future__ import annotations

import datetime
import re
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    Field,
    StrictBool,
    StrictInt,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from lms.catalog.isbn import normalize_isbn
from lms.core.money import Money, format_amount
from lms.core.schemas import RequestModel
from lms.core.text import is_valid_email
from lms.core.timeutil import format_datetime, parse_date
from lms.ill.accrual import accrued_late_fee, outgoing_overdue
from lms.ill.models import IllOutgoing, IllPartner, IllRequest
from lms.ill.rules import (
    MAX_DAILY_LATE_FEE,
    MAX_PARTNER_OUTGOING,
    MAX_REPLACEMENT_COST,
    MAX_REQUEST_FEE,
    MIN_FEE,
    MIN_PARTNER_OUTGOING,
    MIN_REPLACEMENT_COST,
)

__all__ = [  # the limits and ``outgoing_overdue`` stay importable from here
    "MAX_DAILY_LATE_FEE",
    "MAX_REPLACEMENT_COST",
    "MAX_REQUEST_FEE",
    "MIN_REPLACEMENT_COST",
    "BranchIn",
    "IllActivityOut",
    "IllSummaryOut",
    "OutgoingCreateIn",
    "OutgoingOut",
    "OutgoingStatus",
    "PartnerCreateIn",
    "PartnerOut",
    "PartnerPatchIn",
    "ProcessOut",
    "ReceiveIn",
    "RejectIn",
    "RenewalAnswerIn",
    "RequestCreateIn",
    "RequestOut",
    "RequestStatus",
    "SendIn",
    "ShipIn",
    "outgoing_out",
    "outgoing_overdue",
    "partner_out",
    "request_out",
]

# --- shared field types and validators ------------------------------------------------

# The status names, for the filters of the list endpoints (used by the API layer).
RequestStatus = Literal[
    "requested", "sent", "rejected", "received", "on_loan", "returned", "uncollected", "closed", "cancelled", "lost"
]
OutgoingStatus = Literal["requested", "shipped", "declined", "returned", "lost"]

_CODE_RE = re.compile(r"^[A-Z0-9]{2,10}$")

Id = StrictInt
Name = Annotated[str, Field(min_length=1, max_length=200)]


def _parse_date_value(value: Any) -> datetime.date:
    if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
        return value
    return parse_date(value)


DateValue = Annotated[datetime.date, BeforeValidator(_parse_date_value)]


def _normalize_email(value: str) -> str:
    value = value.lower()
    if len(value) > 254 or not is_valid_email(value):
        raise ValueError("invalid e-mail address")
    return value


# --- output helpers: stored values shown as text --------------------------------------


def _text(value: Any) -> Any:
    """A date, date-time or amount as the API shows it; ``None`` and other values stay as they are."""
    if isinstance(value, datetime.datetime):
        return format_datetime(value)
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format_amount(value)
    return value


def _from_row(model: type[BaseModel], row: object, **overrides: Any) -> Any:
    """``model`` filled from the attributes of ``row`` with the same names; ``overrides`` win.

    Dates, date-times and amounts are turned into text.
    """
    values = {name: getattr(row, name) for name in model.model_fields if name not in overrides}
    return model.model_validate({name: _text(value) for name, value in {**values, **overrides}.items()})


# --- partners ---------------------------------------------------------------------


def _within(value: Any, low: Any, high: Any, problem: str) -> Any:
    if not low <= value <= high:
        raise ValueError(problem)
    return value


class _RangeChecks:
    """The value rules of 26.1 for partners (``max_outgoing``, ``request_fee``, ``daily_late_fee``)."""

    @field_validator("request_fee", check_fields=False)
    @classmethod
    def _request_fee_range(cls, value: Decimal) -> Decimal:
        return _within(value, MIN_FEE, MAX_REQUEST_FEE, f"request_fee must be between {MIN_FEE} and {MAX_REQUEST_FEE}")

    @field_validator("daily_late_fee", check_fields=False)
    @classmethod
    def _daily_late_fee_range(cls, value: Decimal) -> Decimal:
        return _within(
            value, MIN_FEE, MAX_DAILY_LATE_FEE, f"daily_late_fee must be between {MIN_FEE} and {MAX_DAILY_LATE_FEE}"
        )

    @field_validator("max_outgoing", check_fields=False)
    @classmethod
    def _max_outgoing_range(cls, value: int) -> int:
        return _within(
            value,
            MIN_PARTNER_OUTGOING,
            MAX_PARTNER_OUTGOING,
            f"max_outgoing must be between {MIN_PARTNER_OUTGOING} and {MAX_PARTNER_OUTGOING}",
        )


class PartnerCreateIn(_RangeChecks, RequestModel):
    code: str
    name: Name
    email: str
    request_fee: Money
    daily_late_fee: Money
    max_outgoing: Id

    @field_validator("code")
    @classmethod
    def _code(cls, value: str) -> str:
        value = value.upper()
        if not _CODE_RE.match(value):
            raise ValueError("code must be 2-10 characters from A-Z and 0-9")
        return value

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return _normalize_email(value)


# What a null value of each ``PartnerPatchIn`` field is reported as (the type error of the field).
_NULL_PROBLEMS = {
    "name": ("string_type", "Input should be a valid string"),
    "email": ("string_type", "Input should be a valid string"),
    "request_fee": ("amount_type", 'amount must be a string such as "12.50"'),
    "daily_late_fee": ("amount_type", 'amount must be a string such as "12.50"'),
    "max_outgoing": ("int_type", "Input should be a valid integer"),
    "is_active": ("bool_type", "Input should be a valid boolean"),
}


class PartnerPatchIn(_RangeChecks, RequestModel):
    """Any subset of the fields; ``null`` is not accepted for any of them."""

    name: Name | None = None
    email: str | None = None
    request_fee: Money | None = None
    daily_late_fee: Money | None = None
    max_outgoing: Id | None = None
    is_active: StrictBool | None = None

    @field_validator(*_NULL_PROBLEMS, mode="before")
    @classmethod
    def _reject_null(cls, value: Any, info: ValidationInfo) -> Any:
        if value is None:
            error_type, message = _NULL_PROBLEMS[info.field_name or ""]
            raise PydanticCustomError(error_type, message)
        return value

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return _normalize_email(value)


class PartnerOut(BaseModel):
    id: int
    code: str
    name: str
    email: str
    request_fee: str
    daily_late_fee: str
    max_outgoing: int
    is_active: bool
    open_incoming: int
    open_outgoing: int


def partner_out(p: IllPartner, open_incoming: int = 0, open_outgoing: int = 0) -> PartnerOut:
    return _from_row(PartnerOut, p, open_incoming=open_incoming, open_outgoing=open_outgoing)


# --- incoming requests --------------------------------------------------------------


class RequestCreateIn(RequestModel):
    member_id: Id | None = None
    title: Name
    author: Name
    isbn: str | None = None

    @field_validator("isbn")
    @classmethod
    def _isbn(cls, value: str | None) -> str | None:
        return normalize_isbn(value) if value is not None else None


class SendIn(RequestModel):
    partner_id: Id


class RejectIn(RequestModel):
    reason: Annotated[str, Field(min_length=1, max_length=200)]


class ReceiveIn(RequestModel):
    partner_due_on: DateValue
    replacement_cost: Money
    pickup_branch_id: Id

    @field_validator("replacement_cost")
    @classmethod
    def _cost(cls, value: Decimal) -> Decimal:
        return _within(
            value,
            MIN_REPLACEMENT_COST,
            MAX_REPLACEMENT_COST,
            f"replacement_cost must be between {MIN_REPLACEMENT_COST} and {MAX_REPLACEMENT_COST}",
        )


class BranchIn(RequestModel):
    branch_id: Id


class RenewalAnswerIn(RequestModel):
    approved: StrictBool
    partner_due_on: DateValue | None = None

    @model_validator(mode="after")
    def _date_needed(self) -> RenewalAnswerIn:
        if self.approved and self.partner_due_on is None:
            raise ValueError("partner_due_on is required when the renewal is approved")
        return self


class RequestOut(BaseModel):
    id: int
    member_id: int
    title: str
    author: str
    isbn: str | None
    status: str
    partner_id: int | None
    tried_partner_ids: list[int]
    pickup_branch_id: int | None
    received_on: str | None
    collect_until: str | None
    partner_due_on: str | None
    due_on: str | None
    replacement_cost: str | None
    renewal: str
    collected_on: str | None
    returned_on: str | None
    closed_on: str | None
    cancel_reason: str | None
    reject_reason: str | None
    created_at: str
    overdue: bool
    accrued_late_fee: str


def request_out(r: IllRequest, today: datetime.date) -> RequestOut:
    return _from_row(
        RequestOut,
        r,
        tried_partner_ids=list(r.tried_partner_ids or []),
        overdue=r.is_overdue_on(today),
        accrued_late_fee=accrued_late_fee(r, today),
    )


# --- outgoing requests --------------------------------------------------------------


class OutgoingCreateIn(RequestModel):
    partner_id: Id
    book_id: Id


class ShipIn(RequestModel):
    copy_id: Id


class OutgoingOut(BaseModel):
    id: int
    partner_id: int
    book_id: int
    status: str
    copy_id: int | None
    shipped_on: str | None
    due_on: str | None
    returned_on: str | None
    amount_due: str | None
    created_at: str
    overdue: bool
    book_title: str
    barcode: str | None


def outgoing_out(o: IllOutgoing, today: datetime.date, book_title: str, barcode: str | None) -> OutgoingOut:
    return _from_row(
        OutgoingOut, o, overdue=outgoing_overdue(o, today), book_title=book_title, barcode=barcode
    )


# --- processing, member summary and activity report ----------------------------------


class ProcessOut(BaseModel):
    uncollected: int
    overdue_outgoing: int


class IllSummaryOut(BaseModel):
    open_requests: int
    on_loan: int
    overdue: int


class IllActivityOut(BaseModel):
    partner_id: int
    partner_code: str
    sent: int
    rejected: int
    received: int
    late_returns: int
    outgoing_shipped: int
    outgoing_returned: int
    outgoing_lost: int
    amount_due: str
