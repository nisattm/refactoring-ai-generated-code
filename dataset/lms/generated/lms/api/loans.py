"""Loan endpoints (section 9.2)."""

from __future__ import annotations

import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import PositiveId, now_of, optional_date, require_own, settings_of, today_of
from lms.auth.deps import CurrentPrincipal, StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, PageParams, paginate
from lms.loans import service
from lms.loans.schemas import LoanCreateIn, LoanOut, LoanStatus, ReturnIn, loan_out
from lms.members.service import get_member_or_404

router = APIRouter(tags=["loans"])

LoanId = PositiveId
MemberId = PositiveId

OWN_LOANS_ONLY = "Only your own loans can be accessed"


def _loan_page(
    db: Session,
    request: Request,
    page: PageParams,
    *,
    member_id: int | None,
    copy_id: int | None,
    book_id: int | None,
    branch_id: int | None,
    status: str | None,
    overdue: bool | None,
    due_before: datetime.date | None,
) -> Page[LoanOut]:
    """One page of the loans that match the filters (``member_id`` is ``None`` for all members)."""
    holidays = settings_of(request).holidays
    day = today_of(request)
    stmt = service.loan_list_stmt(
        day,
        member_id=member_id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=due_before,
    )
    return paginate(db, stmt, page, lambda loan: loan_out(loan, day, holidays))


@router.post("/loans", response_model=LoanOut, status_code=201)
def lend(body: LoanCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> LoanOut:
    body.check()
    holidays = settings_of(request).holidays
    now = now_of(request)
    loan = service.lend(
        db, now, staff.user, holidays, member_id=body.member_id, card_no=body.card_no, copy_id=body.copy_id, barcode=body.barcode
    )
    return loan_out(loan, now.date(), holidays)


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
        db,
        request,
        page,
        member_id=member_id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=optional_date("due_before", due_before),
    )


@router.get("/loans/{loan_id}", response_model=LoanOut)
def get_loan(loan_id: LoanId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> LoanOut:
    loan = service.get_loan_or_404(db, loan_id)
    require_own(principal, loan.member_id, OWN_LOANS_ONLY)
    return loan_out(loan, today_of(request), settings_of(request).holidays)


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
    due = optional_date("due_before", due_before)
    member = get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_LOANS_ONLY)
    return _loan_page(
        db,
        request,
        page,
        member_id=member.id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=due,
    )


@router.post("/loans/{loan_id}/renew", response_model=LoanOut)
def renew_loan(loan_id: LoanId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> LoanOut:
    holidays = settings_of(request).holidays
    now = now_of(request)
    loan = service.get_loan_or_404(db, loan_id)
    require_own(principal, loan.member_id, OWN_LOANS_ONLY)
    return loan_out(service.renew(db, now, principal.user, holidays, loan), now.date(), holidays)


@router.post("/loans/{loan_id}/return", response_model=LoanOut)
def return_loan(loan_id: LoanId, body: ReturnIn, request: Request, db: SessionDep, staff: StaffOnly) -> LoanOut:
    body.check()
    holidays = settings_of(request).holidays
    now = now_of(request)
    loan = service.get_loan_or_404(db, loan_id)
    service.return_loan(
        db, now, staff.user, holidays, loan,
        branch_id=body.branch_id, condition=body.condition, damage_fee=body.damage_fee,
    )
    return loan_out(loan, now.date(), holidays)


@router.post("/loans/{loan_id}/report-lost", response_model=LoanOut)
def report_lost(loan_id: LoanId, request: Request, db: SessionDep, staff: StaffOnly) -> LoanOut:
    holidays = settings_of(request).holidays
    now = now_of(request)
    loan = service.report_lost(db, now, staff.user, holidays, service.get_loan_or_404(db, loan_id))
    return loan_out(loan, now.date(), holidays)
