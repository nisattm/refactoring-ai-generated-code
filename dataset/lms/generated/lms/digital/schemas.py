"""Request and response schemas of digital resources (section 25)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, StrictBool, StrictInt

from lms.core.money import Money, format_amount
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime, parse_date
from lms.digital.models import DigitalHold, DigitalLicense, DigitalLoan, DigitalResource, DigitalSession
from lms.digital.rules import MAX_COST, MAX_LOAN_DAYS, MIN_COST, MIN_LOAN_DAYS

ResourceKind = Literal["ebook", "database"]
LicenseModel = Literal["perpetual", "subscription"]
LicenseStatus = Literal["pending", "active", "ended", "cancelled"]
LoanStatus = Literal["open", "returned", "expired"]
HoldStatus = Literal["waiting", "ready", "fulfilled", "cancelled", "expired"]

Id = StrictInt
Title = Annotated[str, Field(min_length=1, max_length=200)]
Provider = Annotated[str, Field(min_length=1, max_length=100)]

# Default of a field of a patch body that was not sent. The field type does not allow ``null``, so a sent
# ``null`` is rejected; the default itself is never validated, and ``model_fields_set`` tells sent from not sent.
NOT_SENT: Any = None


def _parse_date_value(value: Any) -> datetime.date:
    if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
        return value
    return parse_date(value)


def _check_loan_days(value: int | None) -> int | None:
    if value is not None and not MIN_LOAN_DAYS <= value <= MAX_LOAN_DAYS:
        raise ValueError(f"loan_days must be between {MIN_LOAN_DAYS} and {MAX_LOAN_DAYS}")
    return value


def _check_cost(value: Decimal) -> Decimal:
    if not MIN_COST <= value <= MAX_COST:
        raise ValueError(f"cost must be between {format_amount(MIN_COST)} and {format_amount(MAX_COST)}")
    return value


DateValue = Annotated[datetime.date, BeforeValidator(_parse_date_value)]
LoanDays = Annotated[Id | None, AfterValidator(_check_loan_days)]
LicenseCost = Annotated[Money, AfterValidator(_check_cost)]


def _opt(value: datetime.date | None) -> str | None:
    """A date as ISO text, a date-time as shown in responses; ``None`` stays ``None``."""
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return format_datetime(value)
    return value.isoformat()


# --- resources -------------------------------------------------------------------------------


class ResourceCreateIn(RequestModel):
    kind: ResourceKind
    title: Title
    provider: Provider
    book_id: Id | None = None
    loan_days: LoanDays = None


class ResourcePatchIn(RequestModel):
    """Any subset of the fields; ``kind`` cannot be changed (unknown field, 422)."""

    title: Title = NOT_SENT
    provider: Provider = NOT_SENT
    book_id: Id | None = None
    loan_days: LoanDays = None
    is_active: StrictBool = NOT_SENT


class ResourceOut(BaseModel):
    id: int
    kind: str
    title: str
    provider: str
    book_id: int | None
    loan_days: int | None
    is_active: bool
    created_at: str
    capacity: int
    in_use: int
    available: int
    waiting_holds: int


def resource_out(
    r: DigitalResource, *, capacity: int, in_use: int, available: int, waiting_holds: int
) -> ResourceOut:
    return ResourceOut(
        id=r.id,
        kind=r.kind,
        title=r.title,
        provider=r.provider,
        book_id=r.book_id,
        loan_days=r.loan_days,
        is_active=r.is_active,
        created_at=format_datetime(r.created_at),
        capacity=capacity,
        in_use=in_use,
        available=available,
        waiting_holds=waiting_holds,
    )


class CalendarDayOut(BaseModel):
    date: str
    capacity: int


class CalendarOut(BaseModel):
    resource_id: int
    days: list[CalendarDayOut]


# --- licenses --------------------------------------------------------------------------------


class LicenseCreateIn(RequestModel):
    model: LicenseModel
    copies: Id
    starts_on: DateValue
    ends_on: DateValue | None = None
    cost: LicenseCost
    order_id: Id | None = None


class LicensePatchIn(RequestModel):
    copies: Id = NOT_SENT
    cost: LicenseCost = NOT_SENT
    ends_on: DateValue | None = None


class LicenseRenewIn(RequestModel):
    ends_on: DateValue
    cost: LicenseCost
    order_id: Id | None = None


class LicenseOut(BaseModel):
    id: int
    resource_id: int
    model: str
    copies: int
    starts_on: str
    ends_on: str | None
    cost: str
    order_id: int | None
    cancelled_on: str | None
    status: str


class ExpiringLicenseOut(LicenseOut):
    resource_title: str


def license_out(lic: DigitalLicense, today: datetime.date) -> LicenseOut:
    return LicenseOut(
        id=lic.id,
        resource_id=lic.resource_id,
        model=lic.model,
        copies=lic.copies,
        starts_on=lic.starts_on.isoformat(),
        ends_on=_opt(lic.ends_on),
        cost=format_amount(lic.cost),
        order_id=lic.order_id,
        cancelled_on=_opt(lic.cancelled_on),
        status=lic.status_on(today),
    )


def expiring_license_out(lic: DigitalLicense, today: datetime.date, resource_title: str) -> ExpiringLicenseOut:
    return ExpiringLicenseOut(**license_out(lic, today).model_dump(), resource_title=resource_title)


# --- loans, holds, sessions ------------------------------------------------------------------


class ActionCreateIn(RequestModel):
    """Body of the borrow, hold and session requests: a member sends no ``member_id``, staff must."""

    resource_id: Id
    member_id: Id | None = None


class LoanOut(BaseModel):
    id: int
    resource_id: int
    member_id: int
    hold_id: int | None
    borrowed_at: str
    due_at: str
    renewed: bool
    renewed_at: str | None
    status: str
    ended_at: str | None


def loan_out(loan: DigitalLoan, now: datetime.datetime) -> LoanOut:
    return LoanOut(
        id=loan.id,
        resource_id=loan.resource_id,
        member_id=loan.member_id,
        hold_id=loan.hold_id,
        borrowed_at=format_datetime(loan.borrowed_at),
        due_at=format_datetime(loan.due_at),
        renewed=loan.renewed,
        renewed_at=_opt(loan.renewed_at),
        status=loan.effective_status(now),
        ended_at=_opt(loan.effective_ended_at(now)),
    )


class HoldOut(BaseModel):
    id: int
    resource_id: int
    member_id: int
    status: str
    created_at: str
    ready_at: str | None
    ready_until: str | None
    closed_at: str | None
    cancel_reason: str | None
    position: int | None


def hold_out(hold: DigitalHold, position: int | None) -> HoldOut:
    return HoldOut(
        id=hold.id,
        resource_id=hold.resource_id,
        member_id=hold.member_id,
        status=hold.status,
        created_at=format_datetime(hold.created_at),
        ready_at=_opt(hold.ready_at),
        ready_until=_opt(hold.ready_until),
        closed_at=_opt(hold.closed_at),
        cancel_reason=hold.cancel_reason,
        position=position,
    )


class SessionOut(BaseModel):
    id: int
    resource_id: int
    member_id: int
    started_at: str
    expires_at: str
    closed_at: str | None
    open: bool


def session_out(session: DigitalSession, now: datetime.datetime) -> SessionOut:
    return SessionOut(
        id=session.id,
        resource_id=session.resource_id,
        member_id=session.member_id,
        started_at=format_datetime(session.started_at),
        expires_at=format_datetime(session.expires_at),
        closed_at=_opt(session.closed_at),
        open=session.is_open(now),
    )


class ProcessOut(BaseModel):
    expired_loans: int
    expired_holds: int
    holds_ready: int
    due_soon_notices: int


class DigitalSummaryOut(BaseModel):
    open_loans: int
    waiting_holds: int
    ready_holds: int


class DigitalUsageOut(BaseModel):
    resource_id: int
    kind: str
    title: str
    loans: int
    renewals: int
    holds_placed: int
    holds_expired: int
    sessions: int
    license_cost: str
