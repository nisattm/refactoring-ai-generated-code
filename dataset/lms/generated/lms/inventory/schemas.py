"""Request and response schemas of the inventory counts."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictInt

from lms.core.schemas import RequestModel
from lms.inventory import rules
from lms.inventory.rules import MAX_YEAR, MIN_YEAR

__all__ = ["MAX_YEAR", "MIN_YEAR"]

CountStatus = Literal[*rules.COUNT_STATUSES]
ScanResult = Literal[*rules.SCAN_RESULTS]
Outcome = Literal[*rules.LINE_OUTCOMES]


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
    # One counter for each of ``rules.PROBLEM_RESULTS``: the fields must be exactly those names, in that order
    # (checked by ``check_problem_fields``). A comment, not a docstring, so that the OpenAPI schema stays the same.
    unknown: int
    duplicate: int
    found_lost: int
    withdrawn: int
    wrong_branch: int
    unexpected_status: int
    out_of_scope: int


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
    id: int
    count_id: int
    barcode: str
    copy_id: int | None
    result: str
    scanned_at: str
    scanned_by: int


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


def check_problem_fields() -> None:
    """Raise if ``ProblemsOut`` and ``rules.PROBLEM_RESULTS`` differ, so that a new result is not dropped silently."""
    if tuple(ProblemsOut.model_fields) != rules.PROBLEM_RESULTS:
        raise RuntimeError("ProblemsOut must have exactly the fields of rules.PROBLEM_RESULTS")


check_problem_fields()
