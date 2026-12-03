"""Request and response schemas of printing."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, Field, StrictBool, StrictInt, field_validator

from lms.core.money import ZERO, format_amount
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime
from lms.printing.models import (
    JOB_CANCELLED,
    JOB_EXPIRED,
    JOB_FAILED,
    JOB_PRINTED,
    JOB_QUEUED,
    PRINTER_ACTIVE,
    PRINTER_OUT_OF_SERVICE,
    PRINTER_RETIRED,
    Printer,
    PrintJob,
    PrintPack,
)
from lms.printing.rules import (
    MAX_COPIES,
    MAX_PAGES,
    MAX_PAPER,
    MIN_COPIES,
    MIN_PAGES,
    MIN_REFILL_SHEETS,
    PRINTER_CODE_PATTERN,
    REASON_MAX_LENGTH,
    REASON_MIN_LENGTH,
    TITLE_MAX_LENGTH,
)

PrinterStatus = Literal[PRINTER_ACTIVE, PRINTER_OUT_OF_SERVICE, PRINTER_RETIRED]
JobStatus = Literal[JOB_QUEUED, JOB_PRINTED, JOB_CANCELLED, JOB_EXPIRED, JOB_FAILED]

_Out = TypeVar("_Out", bound=BaseModel)


# --- requests --------------------------------------------------------------------------------


class PrinterCreateIn(RequestModel):
    branch_id: StrictInt
    code: str
    name: Annotated[str, Field(min_length=1, max_length=200)]
    color: StrictBool
    duplex: StrictBool

    @field_validator("code")
    @classmethod
    def _code(cls, value: str) -> str:
        if PRINTER_CODE_PATTERN.fullmatch(value) is None:
            raise ValueError('code must be "PR-" followed by 3 digits')
        return value


class PrinterPatchIn(RequestModel):
    """Any subset of the fields; an explicit ``null`` is not accepted for any of them."""

    name: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    color: StrictBool | None = None
    duplex: StrictBool | None = None
    status: PrinterStatus | None = None

    @field_validator("name", "color", "duplex", "status", mode="before")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("this field cannot be null")
        return value


class RefillIn(RequestModel):
    sheets: Annotated[StrictInt, Field(ge=MIN_REFILL_SHEETS, le=MAX_PAPER)]


class PrintJobIn(RequestModel):
    member_id: StrictInt | None = None
    printer_id: StrictInt
    title: Annotated[str, Field(min_length=1, max_length=TITLE_MAX_LENGTH)]
    pages: Annotated[StrictInt, Field(ge=MIN_PAGES, le=MAX_PAGES)]
    copies: Annotated[StrictInt, Field(ge=MIN_COPIES, le=MAX_COPIES)] = 1
    color: StrictBool = False
    duplex: StrictBool = False


class FailIn(RequestModel):
    reason: Annotated[str, Field(min_length=REASON_MIN_LENGTH, max_length=REASON_MAX_LENGTH)]


class ReleaseByCardIn(RequestModel):
    printer_id: StrictInt
    card_no: Annotated[str, Field(min_length=1)]


# --- responses -------------------------------------------------------------------------------


def _from_attributes(model: type[_Out], source: object, **overrides: Any) -> _Out:
    """``model`` filled from the attributes of ``source`` with the same names; ``overrides`` replace or add fields."""
    values = {name: getattr(source, name) for name in model.model_fields if name not in overrides}
    return model.model_validate({**values, **overrides})


def _datetime_or_none(value: datetime.datetime | None) -> str | None:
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
    return _from_attributes(
        PrintJobOut,
        job,
        printer=JobPrinterOut.model_validate(printer, from_attributes=True),
        submitted_at=format_datetime(job.submitted_at),
        released_at=_datetime_or_none(job.released_at),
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
    return _from_attributes(PackOut, pack, bought_on=pack.bought_on.isoformat())


class QuotaOut(BaseModel):
    month: str
    membership_type: str
    free_pages: int
    free_pages_used: int
    free_pages_left: int
    pack_pages_left: int
    pages_printed: int
    amount_charged: str


class PrintingProcessOut(BaseModel):
    jobs_expired: int


ProcessOut = PrintingProcessOut  # the name the API layer and ``jobs.py`` import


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
