"""Inventory count endpoints (section 32.2)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from lms.api.common import PositiveId, no_content, now_of, paginate_rows, settings_of
from lms.auth.deps import StaffOnly
from lms.catalog.schemas import CopyOut, copy_out
from lms.catalog.service import get_copy_or_404
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate
from lms.inventory import closing, counts, missing
from lms.inventory.models import InventoryScan
from lms.inventory.schemas import (
    AddedScanOut,
    ApplyOut,
    CountDetailOut,
    CountIn,
    CountOut,
    CountStatus,
    FoundIn,
    LineOut,
    Outcome,
    ProcessOut,
    ScanOut,
    ScanResult,
    ScansAddedOut,
    ScansIn,
)

router = APIRouter(tags=["inventory"])

CountId = PositiveId
ScanId = PositiveId
CopyId = PositiveId

#: The lines of a count can be read once the count is closed.
LINES_READABLE_STATUSES = ("closed", "applied")


def _added_scan_out(scan: InventoryScan) -> AddedScanOut:
    return AddedScanOut(id=scan.id, barcode=scan.barcode, copy_id=scan.copy_id, result=scan.result)


@router.post("/inventory-counts", response_model=CountDetailOut, status_code=201)
def start_count(body: CountIn, request: Request, db: SessionDep, staff: StaffOnly) -> CountDetailOut:
    count = counts.start_count(
        db,
        now_of(request),
        staff.user,
        settings_of(request).holidays,
        branch_id=body.branch_id,
        name=body.name,
        shelf_prefix=body.shelf_prefix,
    )
    return counts.count_detail_out(db, count)


@router.get("/inventory-counts", response_model=Page[CountOut])
def list_counts(
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    branch_id: Annotated[int | None, Query()] = None,
    status: Annotated[CountStatus | None, Query()] = None,
) -> Page[CountOut]:
    return paginate(db, counts.list_stmt(branch_id=branch_id, status=status), page, lambda c: counts.count_out(db, c))


@router.get("/inventory-counts/{count_id}", response_model=CountDetailOut)
def get_count(count_id: CountId, db: SessionDep, _: StaffOnly) -> CountDetailOut:
    return counts.count_detail_out(db, counts.get_count_or_404(db, count_id))


@router.post("/inventory-counts/{count_id}/scans", response_model=ScansAddedOut, status_code=201)
def add_scans(count_id: CountId, body: ScansIn, request: Request, db: SessionDep, staff: StaffOnly) -> ScansAddedOut:
    count = counts.get_count_or_404(db, count_id)
    scans = counts.add_scans(db, now_of(request), staff.user, count, body.barcodes)
    return ScansAddedOut(scans=[_added_scan_out(s) for s in scans])


@router.get("/inventory-counts/{count_id}/scans", response_model=Page[ScanOut])
def list_scans(
    count_id: CountId,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    result: Annotated[ScanResult | None, Query()] = None,
) -> Page[ScanOut]:
    counts.get_count_or_404(db, count_id)
    return paginate(db, counts.scan_list_stmt(count_id, result), page, counts.scan_out)


@router.delete("/inventory-scans/{scan_id}", status_code=204)
def remove_scan(scan_id: ScanId, request: Request, db: SessionDep, staff: StaffOnly) -> Response:
    counts.remove_scan(db, now_of(request), staff.user, counts.get_scan_or_404(db, scan_id))
    return no_content()


@router.post("/inventory-counts/{count_id}/close", response_model=CountDetailOut)
def close_count(count_id: CountId, request: Request, db: SessionDep, staff: StaffOnly) -> CountDetailOut:
    count = counts.get_count_or_404(db, count_id)
    closing.close_count(db, now_of(request), staff.user, count)
    return counts.count_detail_out(db, count)


@router.post("/inventory-counts/{count_id}/cancel", response_model=CountDetailOut)
def cancel_count(count_id: CountId, request: Request, db: SessionDep, staff: StaffOnly) -> CountDetailOut:
    count = counts.cancel_count(db, now_of(request), staff.user, counts.get_count_or_404(db, count_id))
    return counts.count_detail_out(db, count)


@router.post("/inventory-counts/{count_id}/apply", response_model=ApplyOut)
def apply_count(count_id: CountId, request: Request, db: SessionDep, staff: StaffOnly) -> ApplyOut:
    count = counts.get_count_or_404(db, count_id)
    marked, found, relocated = closing.apply_count(
        db, now_of(request), staff.user, settings_of(request).holidays, count
    )
    return ApplyOut(missing_marked=marked, found=found, relocated=relocated)


@router.get("/inventory-counts/{count_id}/lines", response_model=Page[LineOut])
def list_lines(
    count_id: CountId,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    outcome: Annotated[Outcome | None, Query()] = None,
) -> Page[LineOut]:
    count = counts.get_count_or_404(db, count_id)
    if count.status not in LINES_READABLE_STATUSES:
        raise counts.invalid_count_status(count, "reading the lines")
    return paginate_rows(db, closing.line_list_stmt(count_id, outcome), page, closing.line_out, page_type=Page[LineOut])


@router.post("/copies/{copy_id}/found", response_model=CopyOut)
def copy_found(copy_id: CopyId, body: FoundIn, request: Request, db: SessionDep, staff: StaffOnly) -> CopyOut:
    copy = get_copy_or_404(db, copy_id)
    copy = missing.found_copy(db, now_of(request), staff.user, settings_of(request).holidays, copy, body.branch_id)
    return copy_out(copy)


@router.post("/inventory/process", response_model=ProcessOut)
def process(request: Request, db: SessionDep, staff: StaffOnly) -> ProcessOut:
    expired, lost = missing.process(db, now_of(request), staff.user)
    return ProcessOut(expired_counts=expired, marked_lost=lost)
