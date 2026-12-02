"""Loan endpoints (section 9.2)."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import (
    LoanId,
    MemberId,
    ensure_own_or_staff,
    now_of,
    parse_date_query,
    settings_of,
    today_of,
)
from lms.auth.deps import CurrentPrincipal, StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate
from lms.loans import service
from lms.loans.schemas import LoanCreateIn, LoanOut, LoanStatus, ReturnIn, loan_out
from lms.members.service import get_member_or_404

if TYPE_CHECKING:
    from lms.loans.models import Loan

router = APIRouter(tags=["loans"])

_OWN_LOANS_ONLY = "Only your own loans can be accessed"


def _loan_out(request: Request, loan: Loan, day: datetime.date) -> LoanOut:
    """The response for ``loan`` as seen on ``day``, using the configured holidays."""
    return loan_out(loan, day, settings_of(request).holidays)


def _loan_page(
    request: Request,
    db: Session,
    page: PageDep,
    *,
    member_id: int | None,
    copy_id: int | None,
    book_id: int | None,
    branch_id: int | None,
    status: LoanStatus | None,
    overdue: bool | None,
    due_before: str | None,
) -> Page[LoanOut]:
    """One page of loans matching the filters; ``due_before`` is the raw query value."""
    day = today_of(request)
    stmt = service.loan_list_stmt(
        day,
        member_id=member_id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=parse_date_query("due_before", due_before),
    )
    return paginate(db, stmt, page, lambda loan: _loan_out(request, loan, day))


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
    return _loan_out(request, loan, now.date())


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
def get_loan(loan_id: LoanId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> LoanOut:
    loan = service.get_loan_or_404(db, loan_id)
    ensure_own_or_staff(principal, loan.member_id, _OWN_LOANS_ONLY)
    return _loan_out(request, loan, today_of(request))


@router.get("/members/{member_id}/loans", response_model=Page[LoanOut])
def list_member_loans(
    member_id: MemberId,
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
def renew_loan(loan_id: LoanId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> LoanOut:
    now = now_of(request)
    loan = service.get_loan_or_404(db, loan_id)
    ensure_own_or_staff(principal, loan.member_id, _OWN_LOANS_ONLY)
    renewed = service.renew(db, now, principal.user, settings_of(request).holidays, loan)
    return _loan_out(request, renewed, now.date())


@router.post("/loans/{loan_id}/return", response_model=LoanOut)
def return_loan(loan_id: LoanId, body: ReturnIn, request: Request, db: SessionDep, staff: StaffOnly) -> LoanOut:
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
    return _loan_out(request, loan, now.date())


@router.post("/loans/{loan_id}/report-lost", response_model=LoanOut)
def report_lost(loan_id: LoanId, request: Request, db: SessionDep, staff: StaffOnly) -> LoanOut:
    now = now_of(request)
    loan = service.report_lost(db, now, staff.user, settings_of(request).holidays, service.get_loan_or_404(db, loan_id))
    return _loan_out(request, loan, now.date())
