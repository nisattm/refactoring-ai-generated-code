"""Request and response schemas of interlibrary loans: partners, incoming and outgoing requests, reports."""

from __future__ import annotations

import datetime
import re
from decimal import Decimal
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, BeforeValidator, Field, StrictBool, StrictInt, field_validator, model_validator

from lms.catalog.isbn import normalize_isbn
from lms.core.money import Money, format_amount
from lms.core.schemas import RequestModel
from lms.core.text import is_valid_email
from lms.core.timeutil import format_datetime, parse_date
from lms.ill.accrual import accrued_late_fee, is_overdue, outgoing_overdue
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

# --- shared types and validators ----------------------------------------------------------

# The statuses the API can report (the output models type them as plain strings).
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


_Number = TypeVar("_Number", Decimal, int)


def _range_problem(field: str, value: _Number | None, low: _Number, high: _Number) -> str | None:
    """The message when ``value`` is outside ``low`` to ``high``; ``None`` when it fits or is skipped."""
    if value is not None and not low <= value <= high:
        return f"{field} must be between {low} and {high}"
    return None


def _checked(problem: str | None, value: Any) -> Any:
    if problem is not None:
        raise ValueError(problem)
    return value


def fee_range_problems(
    request_fee: Decimal | None = None, daily_late_fee: Decimal | None = None, max_outgoing: int | None = None
) -> list[dict[str, str]]:
    """The value rules of 26.1 for partners; ``None`` skips a field."""
    checks = (
        ("request_fee", _range_problem("request_fee", request_fee, MIN_FEE, MAX_REQUEST_FEE)),
        ("daily_late_fee", _range_problem("daily_late_fee", daily_late_fee, MIN_FEE, MAX_DAILY_LATE_FEE)),
        (
            "max_outgoing",
            _range_problem("max_outgoing", max_outgoing, MIN_PARTNER_OUTGOING, MAX_PARTNER_OUTGOING),
        ),
    )
    return [{"field": field, "problem": problem} for field, problem in checks if problem is not None]


def _date_str(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _amount(value: Decimal | None) -> str | None:
    return format_amount(value) if value is not None else None


def _from_attributes(model: type[BaseModel], source: Any, **overrides: Any) -> Any:
    """``model`` filled from the same-named attributes of ``source``, except the given ``overrides``."""
    values = {name: getattr(source, name) for name in model.model_fields if name not in overrides}
    return model(**values, **overrides)


# --- partners ---------------------------------------------------------------------


def _checked_partner_field(**field: Any) -> Any:
    """The single given partner field when it passes ``fee_range_problems``; otherwise a ``ValueError``."""
    problems = fee_range_problems(**field)
    if problems:
        raise ValueError(problems[0]["problem"])
    return next(iter(field.values()))


class _RangeChecks:
    """Value limits of the partner fees and of the outgoing limit, as in ``fee_range_problems``."""

    @field_validator("request_fee", check_fields=False)
    @classmethod
    def _request_fee_range(cls, value: Any) -> Any:
        return _checked_partner_field(request_fee=value)

    @field_validator("daily_late_fee", check_fields=False)
    @classmethod
    def _daily_late_fee_range(cls, value: Any) -> Any:
        return _checked_partner_field(daily_late_fee=value)

    @field_validator("max_outgoing", check_fields=False)
    @classmethod
    def _max_outgoing_range(cls, value: Any) -> Any:
        return _checked_partner_field(max_outgoing=value)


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


def _absent() -> Any:
    """Default of an optional patch field: absent is allowed, an explicit ``null`` fails the field's type."""
    return Field(default=None)


class PartnerPatchIn(_RangeChecks, RequestModel):
    """Any subset of the fields; ``null`` is not accepted for any of them."""

    name: Name = _absent()
    email: str = _absent()
    request_fee: Money = _absent()
    daily_late_fee: Money = _absent()
    max_outgoing: Id = _absent()
    is_active: StrictBool = _absent()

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
    return _from_attributes(
        PartnerOut,
        p,
        request_fee=format_amount(p.request_fee),
        daily_late_fee=format_amount(p.daily_late_fee),
        open_incoming=open_incoming,
        open_outgoing=open_outgoing,
    )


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
        return _checked(
            _range_problem("replacement_cost", value, MIN_REPLACEMENT_COST, MAX_REPLACEMENT_COST), value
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


_REQUEST_DATE_FIELDS = (
    "received_on", "collect_until", "partner_due_on", "due_on", "collected_on", "returned_on", "closed_on"
)


def request_out(r: IllRequest, today: datetime.date) -> RequestOut:
    return _from_attributes(
        RequestOut,
        r,
        **{name: _date_str(getattr(r, name)) for name in _REQUEST_DATE_FIELDS},
        tried_partner_ids=list(r.tried_partner_ids or []),
        replacement_cost=_amount(r.replacement_cost),
        created_at=format_datetime(r.created_at),
        overdue=is_overdue(r, today),
        accrued_late_fee=format_amount(accrued_late_fee(r, today)),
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
    return _from_attributes(
        OutgoingOut,
        o,
        shipped_on=_date_str(o.shipped_on),
        due_on=_date_str(o.due_on),
        returned_on=_date_str(o.returned_on),
        amount_due=_amount(o.amount_due),
        created_at=format_datetime(o.created_at),
        overdue=outgoing_overdue(o, today),
        book_title=book_title,
        barcode=barcode,
    )


# --- processing and reports ---------------------------------------------------------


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
