"""Copy endpoints (section 8.3)."""

from __future__ import annotations

import datetime
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request

from lms.api.common import BookId, CopyId, now_of, patch_fields, settings_of
from lms.auth.deps import AnyUser, StaffOnly
from lms.catalog import service
from lms.catalog.models import Copy
from lms.catalog.schemas import CopyCreateIn, CopyOut, CopyPatchIn, WithdrawIn, copy_out
from lms.catalog.status import CopyStatus
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate

router = APIRouter(tags=["catalog"])


def _checked_acquired_on(body: CopyCreateIn, day: datetime.date) -> datetime.date:
    """The acquisition date of a new copy: the one sent, or ``day``. It must not be after ``day``."""
    acquired_on = body.acquired_on if body.acquired_on is not None else day
    service.check_acquired_on(acquired_on, day)
    return acquired_on


def _copy_list_stmt(book_id: int, *, status: CopyStatus | None, branch_id: int | None) -> sa.Select[tuple[Copy]]:
    """The copies of a book ordered by id, filtered by status and current branch."""
    stmt = sa.select(Copy).where(Copy.book_id == book_id).order_by(Copy.id)
    if status is not None:
        stmt = stmt.where(Copy.status == status)
    if branch_id is not None:
        stmt = stmt.where(Copy.current_branch_id == branch_id)
    return stmt


@router.post("/books/{book_id}/copies", response_model=CopyOut, status_code=201)
def add_copy(book_id: BookId, body: CopyCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> CopyOut:
    now = now_of(request)
    acquired_on = _checked_acquired_on(body, now.date())
    book = service.get_book_or_404(db, book_id)
    copy = service.add_copy(
        db,
        now,
        staff.user,
        book,
        barcode=body.barcode,
        home_branch_id=body.home_branch_id,
        price=body.price,
        acquired_on=acquired_on,
        shelf_location=body.shelf_location,
        holidays=settings_of(request).holidays,
    )
    return copy_out(copy)


@router.get("/books/{book_id}/copies", response_model=Page[CopyOut])
def list_copies(
    book_id: BookId,
    db: SessionDep,
    _: AnyUser,
    page: PageDep,
    status: Annotated[CopyStatus | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
) -> Page[CopyOut]:
    book = service.get_book_or_404(db, book_id)
    return paginate(db, _copy_list_stmt(book.id, status=status, branch_id=branch_id), page, copy_out)


# The fixed path must be registered before "/copies/{copy_id}", or "by-barcode" would match as an id.
@router.get("/copies/by-barcode/{barcode}", response_model=CopyOut)
def get_copy_by_barcode(barcode: str, db: SessionDep, _: AnyUser) -> CopyOut:
    return copy_out(service.get_copy_by_barcode_or_404(db, barcode.strip()))


@router.get("/copies/{copy_id}", response_model=CopyOut)
def get_copy(copy_id: CopyId, db: SessionDep, _: AnyUser) -> CopyOut:
    return copy_out(service.get_copy_or_404(db, copy_id))


@router.patch("/copies/{copy_id}", response_model=CopyOut)
def update_copy(
    copy_id: CopyId, body: CopyPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> CopyOut:
    fields = patch_fields(body)
    copy = service.get_copy_or_404(db, copy_id)
    return copy_out(service.update_copy(db, now_of(request), staff.user, copy, fields))


@router.post("/copies/{copy_id}/withdraw", response_model=CopyOut)
def withdraw_copy(
    copy_id: CopyId, body: WithdrawIn, request: Request, db: SessionDep, staff: StaffOnly
) -> CopyOut:
    copy = service.get_copy_or_404(db, copy_id)
    return copy_out(service.withdraw_copy(db, now_of(request), staff.user, copy, body.reason))


@router.post("/copies/{copy_id}/repair", response_model=CopyOut)
def repair_copy(copy_id: CopyId, request: Request, db: SessionDep, staff: StaffOnly) -> CopyOut:
    copy = service.get_copy_or_404(db, copy_id)
    return copy_out(service.repair_copy(db, now_of(request), staff.user, copy, settings_of(request).holidays))
