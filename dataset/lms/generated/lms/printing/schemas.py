"""Request and response schemas of printing."""

from __future__ import annotations

import datetime
import re
from decimal import Decimal
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, Field, StrictBool, StrictInt, field_validator

from lms.core.money import ZERO, format_amount
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime
from lms.printing.models import (
    ACTIVE,
    CANCELLED,
    EXPIRED,
    FAILED,
    OUT_OF_SERVICE,
    PRINTED,
    QUEUED,
    RETIRED,
    Printer,
    PrintJob,
    PrintPack,
)
from lms.printing.rules import (
    MAX_COPIES,
    MAX_NAME_LENGTH,
    MAX_PAGES,
    MAX_PAPER,
    MAX_REASON_LENGTH,
    MAX_TITLE_LENGTH,
    MIN_COPIES,
    MIN_PAGES,
    MIN_REASON_LENGTH,
    PRINTER_CODE_PATTERN,
)

PrinterStatus = Literal[ACTIVE, OUT_OF_SERVICE, RETIRED]
JobStatus = Literal[QUEUED, PRINTED, CANCELLED, EXPIRED, FAILED]

_PRINTER_CODE = re.compile(PRINTER_CODE_PATTERN)
_Out = TypeVar("_Out", bound=BaseModel)

PrinterName = Annotated[str, Field(min_length=1, max_length=MAX_NAME_LENGTH)]


# --- requests --------------------------------------------------------------------------------


class PrinterCreateIn(RequestModel):
    branch_id: StrictInt
    code: str
    name: PrinterName
    color: StrictBool
    duplex: StrictBool

    @field_validator("code")
    @classmethod
    def _code(cls, value: str) -> str:
        if _PRINTER_CODE.fullmatch(value) is None:
            raise ValueError('code must be "PR-" followed by 3 digits')
        return value


class PrinterPatchIn(RequestModel):
    """Any subset of the fields; ``null`` is not accepted for any of them.

    The fields are declared without ``| None`` on purpose: the published OpenAPI schema must not offer ``null``.
    """

    name: PrinterName = None  # type: ignore[assignment]
    color: StrictBool = None  # type: ignore[assignment]
    duplex: StrictBool = None  # type: ignore[assignment]
    status: PrinterStatus = None  # type: ignore[assignment]

    @field_validator("name", "color", "duplex", "status", mode="before")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("this field cannot be null")
        return value


class RefillIn(RequestModel):
    sheets: Annotated[StrictInt, Field(ge=1, le=MAX_PAPER)]


class PrintJobIn(RequestModel):
    member_id: StrictInt | None = None
    printer_id: StrictInt
    title: Annotated[str, Field(min_length=1, max_length=MAX_TITLE_LENGTH)]
    pages: Annotated[StrictInt, Field(ge=MIN_PAGES, le=MAX_PAGES)]
    copies: Annotated[StrictInt, Field(ge=MIN_COPIES, le=MAX_COPIES)] = 1
    color: StrictBool = False
    duplex: StrictBool = False


class FailIn(RequestModel):
    reason: Annotated[str, Field(min_length=MIN_REASON_LENGTH, max_length=MAX_REASON_LENGTH)]


class ReleaseByCardIn(RequestModel):
    printer_id: StrictInt
    card_no: Annotated[str, Field(min_length=1)]


# --- responses -------------------------------------------------------------------------------


class _Overlay:
    """A source object whose listed attributes are replaced, for ``model_validate(from_attributes=True)``."""

    def __init__(self, source: object, overrides: dict[str, Any]) -> None:
        self._source = source
        self._overrides = overrides

    def __getattr__(self, name: str) -> Any:
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._source, name)


def _build(model: type[_Out], source: object, **overrides: Any) -> _Out:
    """Read the fields of ``model`` from the attributes of ``source``; ``overrides`` replace converted fields."""
    return model.model_validate(_Overlay(source, overrides), from_attributes=True)


def _format_optional_datetime(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


class PrinterOut(BaseModel):
    id: int
    branch_id: int
    code: str
    name: str
    color: bool
    duplex: bool
    paper_left: int
    status: str
    low_paper: bool


def printer_out(printer: Printer) -> PrinterOut:
    return PrinterOut.model_validate(printer, from_attributes=True)


class JobPrinterOut(BaseModel):
    id: int
    code: str
    branch_id: int


class PrintJobOut(BaseModel):
    id: int
    member_id: int
    printer_id: int
    printer: JobPrinterOut
    title: str
    pages: int
    copies: int
    color: bool
    duplex: bool
    status: str
    submitted_at: str
    released_at: str | None
    sheets: int
    free_pages: int
    pack_pages: int
    charged_pages: int
    fee_id: int | None
    amount: str
    failed_reason: str | None


def job_out(job: PrintJob, printer: Printer, amount: Decimal = ZERO) -> PrintJobOut:
    return _build(
        PrintJobOut,
        job,
        printer=JobPrinterOut.model_validate(printer, from_attributes=True),
        submitted_at=format_datetime(job.submitted_at),
        released_at=_format_optional_datetime(job.released_at),
        amount=format_amount(amount),
    )


class RefusedOut(BaseModel):
    job_id: int
    code: str


class ReleaseByCardOut(BaseModel):
    released: list[int]
    refused: list[RefusedOut]


class PackOut(BaseModel):
    id: int
    member_id: int
    pages: int
    pages_left: int
    bought_on: str
    fee_id: int | None


def pack_out(pack: PrintPack) -> PackOut:
    return _build(PackOut, pack, bought_on=pack.bought_on.isoformat())


class QuotaOut(BaseModel):
    month: str
    membership_type: str
    free_pages: int
    free_pages_used: int
    free_pages_left: int
    pack_pages_left: int
    pages_printed: int
    amount_charged: str


class ProcessOut(BaseModel):
    jobs_expired: int


class PrintingSummaryOut(BaseModel):
    free_pages_left: int
    pack_pages_left: int
    queued_jobs: int


class PrintingReportOut(BaseModel):
    branch_id: int
    jobs_printed: int
    pages: int
    color_pages: int
    sheets: int
    free_pages: int
    pack_pages: int
    charged_pages: int
    revenue: str
    packs_sold: int
    jobs_failed: int
    refunds_pending: str
