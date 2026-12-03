"""Request and response schemas of inventory counts."""

from __future__ import annotations

import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictInt, field_validator

from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime
from lms.inventory import rules

CountStatus = Literal[*rules.COUNT_STATUSES]
ScanResult = Literal[*rules.SCAN_RESULTS]
Outcome = Literal[*rules.OUTCOMES]

# The range of the year of the inventory report; defined in ``rules`` and importable from here.
MIN_YEAR = rules.MIN_YEAR
MAX_YEAR = rules.MAX_YEAR


class CountIn(RequestModel):
    branch_id: StrictInt
    name: Annotated[str, Field(min_length=1, max_length=200)]
    shelf_prefix: Annotated[str, Field(min_length=1, max_length=20)] | None = None


class ScansIn(RequestModel):
    barcodes: Annotated[list[Annotated[str, Field(min_length=1)]], Field(min_length=1, max_length=200)]


class FoundIn(RequestModel):
    branch_id: StrictInt


class SummaryOut(BaseModel):
    expected: int
    found: int
    missing: int
    moved: int
    accuracy: str


class ProblemsOut(BaseModel):
    """One counter for each problem scan result.

    The fields must be exactly ``rules.PROBLEM_RESULTS``, in that order; this is checked when the module is
    imported."""

    unknown: int
    duplicate: int
    found_lost: int
    withdrawn: int
    wrong_branch: int
    unexpected_status: int
    out_of_scope: int


if tuple(ProblemsOut.model_fields) != rules.PROBLEM_RESULTS:
    raise RuntimeError("ProblemsOut must have one field for each of rules.PROBLEM_RESULTS")


class ProgressOut(BaseModel):
    expected: int
    scanned_expected: int
    remaining: int
    problems: ProblemsOut


class CountOut(BaseModel):
    id: int
    branch_id: int
    name: str
    shelf_prefix: str | None
    status: str
    cancel_reason: str | None
    started_at: str
    closed_at: str | None
    applied_at: str | None
    expected: list[int]
    expected_count: int


class CountDetailOut(CountOut):
    progress: ProgressOut
    summary: SummaryOut | None


class ScanOut(BaseModel):
    """A scan; it can be built from the model with ``from_attributes`` (the time is formatted here)."""

    id: int
    count_id: int
    barcode: str
    copy_id: int | None
    result: str
    scanned_at: str
    scanned_by: int

    @field_validator("scanned_at", mode="before")
    @classmethod
    def _format_scanned_at(cls, value: object) -> object:
        return format_datetime(value) if isinstance(value, datetime.datetime) else value


class AddedScanOut(BaseModel):
    id: int
    barcode: str
    copy_id: int | None
    result: str


class ScansAddedOut(BaseModel):
    scans: list[AddedScanOut]


class LineOut(BaseModel):
    copy_id: int
    outcome: str
    barcode: str
    book_title: str
    shelf_location: str | None


class ApplyOut(BaseModel):
    missing_marked: int
    found: int
    relocated: int


class ProcessOut(BaseModel):
    expired_counts: int
    marked_lost: int


class InventoryReportRowOut(BaseModel):
    branch_id: int
    counts_applied: int
    last_applied_on: str
    expected: int
    found: int
    missing: int
    accuracy: str
    missing_now: int
    found_again: int


class InventoryYearReportOut(BaseModel):
    items: list[InventoryReportRowOut]
