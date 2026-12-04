"""Loan endpoints (section 9.2)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy.orm import Session

from lms.api.common import PositiveId, optional_date, own_or_staff
from lms.api.deps import NowDep, SettingsDep, TodayDep
from lms.auth.deps import CurrentPrincipal, StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate
from lms.core.settings import Settings
from lms.loans import service
from lms.loans.schemas import LoanCreateIn, LoanOut, LoanStatus, ReturnIn, loan_out
from lms.members.service import get_member_or_404

router = APIRouter(tags=["loans"])

LoanId = PositiveId
MemberId = PositiveId

_NOT_OWN_MESSAGE = "Only your own loans can be accessed"


def _loan_renderer(day: datetime.date, settings: Settings) -> Callable[[Any], LoanOut]:
    """The conversion of a loan row to its output model, as of `day`."""
    return lambda loan: loan_out(loan, day, settings.holidays)


def _loan_page(
    db: Session,
    page: PageDep,
    day: datetime.date,
    settings: Settings,
    *,
    member_id: int | None,
    copy_id: int | None,
    book_id: int | None,
    branch_id: int | None,
    status: LoanStatus | None,
    overdue: bool | None,
    due_before: str | None,
) -> Page[LoanOut]:
    stmt = service.loan_list_stmt(
        day,
        member_id=member_id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=optional_date("due_before", due_before),
    )
    return paginate(db, stmt, page, _loan_renderer(day, settings))


@router.post("/loans", response_model=LoanOut, status_code=201)
def lend(body: LoanCreateIn, settings: SettingsDep, now: NowDep, db: SessionDep, staff: StaffOnly) -> LoanOut:
    body.check()
    loan = service.lend(
        db, now, staff.user, settings.holidays, member_id=body.member_id, copy_id=body.copy_id, barcode=body.barcode
    )
    return _loan_renderer(now.date(), settings)(loan)


@router.get("/loans", response_model=Page[LoanOut])
def list_loans(
    settings: SettingsDep,
    day: TodayDep,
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
        page,
        day,
        settings,
        member_id=member_id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=due_before,
    )


@router.get("/loans/{loan_id}", response_model=LoanOut)
def get_loan(
    loan_id: LoanId, settings: SettingsDep, day: TodayDep, db: SessionDep, principal: CurrentPrincipal
) -> LoanOut:
    loan = service.get_loan_or_404(db, loan_id)
    own_or_staff(principal, loan.member_id, _NOT_OWN_MESSAGE)
    return _loan_renderer(day, settings)(loan)


@router.get("/members/{member_id}/loans", response_model=Page[LoanOut])
def list_member_loans(
    member_id: MemberId,
    settings: SettingsDep,
    day: TodayDep,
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
    own_or_staff(principal, member.id, _NOT_OWN_MESSAGE)
    return _loan_page(
        db,
        page,
        day,
        settings,
        member_id=member.id,
        copy_id=copy_id,
        book_id=book_id,
        branch_id=branch_id,
        status=status,
        overdue=overdue,
        due_before=due_before,
    )


@router.post("/loans/{loan_id}/renew", response_model=LoanOut)
def renew_loan(
    loan_id: LoanId, settings: SettingsDep, now: NowDep, db: SessionDep, principal: CurrentPrincipal
) -> LoanOut:
    loan = service.get_loan_or_404(db, loan_id)
    own_or_staff(principal, loan.member_id, _NOT_OWN_MESSAGE)
    return _loan_renderer(now.date(), settings)(service.renew(db, now, principal.user, settings.holidays, loan))


@router.post("/loans/{loan_id}/return", response_model=LoanOut)
def return_loan(
    loan_id: LoanId, body: ReturnIn, settings: SettingsDep, now: NowDep, db: SessionDep, staff: StaffOnly
) -> LoanOut:
    body.check()
    loan = service.get_loan_or_404(db, loan_id)
    service.return_loan(
        db, now, staff.user, settings.holidays, loan,
        branch_id=body.branch_id, condition=body.condition, damage_fee=body.damage_fee,
    )
    return _loan_renderer(now.date(), settings)(loan)


@router.post("/loans/{loan_id}/report-lost", response_model=LoanOut)
def report_lost(loan_id: LoanId, settings: SettingsDep, now: NowDep, db: SessionDep, staff: StaffOnly) -> LoanOut:
    loan = service.report_lost(db, now, staff.user, settings.holidays, service.get_loan_or_404(db, loan_id))
    return _loan_renderer(now.date(), settings)(loan)
