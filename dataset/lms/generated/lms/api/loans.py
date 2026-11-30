"""Loan endpoints (section 9.2)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import PositiveId, ensure_own_or_staff, now_of, optional_date_param, settings_of, today_of
from lms.auth.deps import CurrentPrincipal, Principal, StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, PageParams, paginate
from lms.loans import service
from lms.loans.schemas import LoanCreateIn, LoanOut, LoanStatus, ReturnIn, loan_out
from lms.members.service import get_member_or_404

router = APIRouter(tags=["loans"])

LoanId = MemberId = PositiveId


def _own_or_staff(principal: Principal, member_id: int) -> None:
    ensure_own_or_staff(principal, member_id, "Only your own loans can be accessed")


def _loan_page(
    request: Request,
    db: Session,
    page: PageParams,
    *,
    due_before: str | None,
    **filters: Any,
) -> Page[LoanOut]:
    """Paginated loan list; ``filters`` are the arguments of ``service.loan_list_stmt``."""
    day = today_of(request)
    holidays = settings_of(request).holidays
    stmt = service.loan_list_stmt(day, due_before=optional_date_param("due_before", due_before), **filters)
    return paginate(db, stmt, page, lambda loan: loan_out(loan, day, holidays))


@router.post("/loans", response_model=LoanOut, status_code=201)
def lend(body: LoanCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> LoanOut:
    body.check()
    holidays = settings_of(request).holidays
    now = now_of(request)
    loan = service.lend(
        db, now, staff.user, holidays, member_id=body.member_id, copy_id=body.copy_id, barcode=body.barcode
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
        request,
        db,
        page,
        due_before=due_before,
        member_id=member_id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
    )


@router.get("/loans/{loan_id}", response_model=LoanOut)
def get_loan(loan_id: LoanId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> LoanOut:
    loan = service.get_loan_or_404(db, loan_id)
    _own_or_staff(principal, loan.member_id)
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
    member = get_member_or_404(db, member_id)
    _own_or_staff(principal, member.id)
    return _loan_page(
        request,
        db,
        page,
        due_before=due_before,
        member_id=member.id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
    )


@router.post("/loans/{loan_id}/renew", response_model=LoanOut)
def renew_loan(loan_id: LoanId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> LoanOut:
    holidays = settings_of(request).holidays
    now = now_of(request)
    loan = service.get_loan_or_404(db, loan_id)
    _own_or_staff(principal, loan.member_id)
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
