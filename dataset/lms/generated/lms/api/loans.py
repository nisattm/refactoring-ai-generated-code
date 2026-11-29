"""Loan endpoints (section 9.2)."""

from __future__ import annotations

import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import (
    PathId,
    ensure_own_or_staff,
    now_of,
    parse_optional_date,
    settings_of,
    today_of,
)
from lms.auth.deps import CurrentPrincipal, StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, PageParams, paginate
from lms.loans import service
from lms.loans.models import Loan
from lms.loans.schemas import LoanCreateIn, LoanOut, LoanStatus, ReturnIn, loan_out
from lms.members.service import get_member_or_404

router = APIRouter(tags=["loans"])

_OWN_LOANS_ONLY = "Only your own loans can be accessed"


def _loan_response(request: Request, loan: Loan, day: datetime.date | None = None) -> LoanOut:
    """Build the loan response for ``day`` (default: today by the configured clock)."""
    return loan_out(loan, day if day is not None else today_of(request), settings_of(request).holidays)


def _loan_page(
    request: Request,
    db: Session,
    page: PageParams,
    *,
    member_id: int | None,
    copy_id: int | None,
    book_id: int | None,
    branch_id: int | None,
    status: LoanStatus | None,
    overdue: bool | None,
    due_before: str | None,
) -> Page[LoanOut]:
    """One page of loans matching the filters, shared by the staff list and the per-member list."""
    day = today_of(request)
    stmt = service.loan_list_stmt(
        day,
        member_id=member_id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=parse_optional_date("due_before", due_before),
    )
    return paginate(db, stmt, page, lambda loan: _loan_response(request, loan, day))


@router.post("/loans", response_model=LoanOut, status_code=201)
def lend(body: LoanCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> LoanOut:
    body.check()
    now = now_of(request)
    loan = service.lend(
        db,
        now,
        staff.user,
        settings_of(request).holidays,
        member_id=body.member_id,
        copy_id=body.copy_id,
        barcode=body.barcode,
    )
    return _loan_response(request, loan, now.date())


@router.get("/loans", response_model=Page[LoanOut])
def list_loans(
    request: Request,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    member_id: Annotated[int | None, Query()] = None,
    copy_id: Annotated[int | None, Query()] = None,
    book_id: Annotated[int | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    status: Annotated[LoanStatus | None, Query()] = None,
    overdue: Annotated[bool | None, Query()] = None,
    due_before: Annotated[str | None, Query()] = None,
) -> Page[LoanOut]:
    return _loan_page(
        request,
        db,
        page,
        member_id=member_id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=due_before,
    )


@router.get("/loans/{loan_id}", response_model=LoanOut)
def get_loan(loan_id: PathId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> LoanOut:
    loan = service.get_loan_or_404(db, loan_id)
    ensure_own_or_staff(principal, loan.member_id, _OWN_LOANS_ONLY)
    return _loan_response(request, loan)


@router.get("/members/{member_id}/loans", response_model=Page[LoanOut])
def list_member_loans(
    member_id: PathId,
    request: Request,
    db: SessionDep,
    principal: CurrentPrincipal,
    page: PageDep,
    copy_id: Annotated[int | None, Query()] = None,
    book_id: Annotated[int | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    status: Annotated[LoanStatus | None, Query()] = None,
    overdue: Annotated[bool | None, Query()] = None,
    due_before: Annotated[str | None, Query()] = None,
) -> Page[LoanOut]:
    member = get_member_or_404(db, member_id)
    ensure_own_or_staff(principal, member.id, _OWN_LOANS_ONLY)
    return _loan_page(
        request,
        db,
        page,
        member_id=member.id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=due_before,
    )


@router.post("/loans/{loan_id}/renew", response_model=LoanOut)
def renew_loan(loan_id: PathId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> LoanOut:
    now = now_of(request)
    loan = service.get_loan_or_404(db, loan_id)
    ensure_own_or_staff(principal, loan.member_id, _OWN_LOANS_ONLY)
    renewed = service.renew(db, now, principal.user, settings_of(request).holidays, loan)
    return _loan_response(request, renewed, now.date())


@router.post("/loans/{loan_id}/return", response_model=LoanOut)
def return_loan(loan_id: PathId, body: ReturnIn, request: Request, db: SessionDep, staff: StaffOnly) -> LoanOut:
    body.check()
    now = now_of(request)
    loan = service.get_loan_or_404(db, loan_id)
    service.return_loan(
        db,
        now,
        staff.user,
        settings_of(request).holidays,
        loan,
        branch_id=body.branch_id,
        condition=body.condition,
        damage_fee=body.damage_fee,
    )
    return _loan_response(request, loan, now.date())


@router.post("/loans/{loan_id}/report-lost", response_model=LoanOut)
def report_lost(loan_id: PathId, request: Request, db: SessionDep, staff: StaffOnly) -> LoanOut:
    now = now_of(request)
    loan = service.get_loan_or_404(db, loan_id)
    lost = service.report_lost(db, now, staff.user, settings_of(request).holidays, loan)
    return _loan_response(request, lost, now.date())
