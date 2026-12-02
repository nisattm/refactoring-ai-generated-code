"""Fee and payment endpoints (section 11.2)."""

from __future__ import annotations

import datetime
from functools import partial
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import FeeId, MemberId, ensure_own_or_staff, now_of, settings_of, today_of
from lms.auth.deps import AdminOnly, CurrentPrincipal, StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate
from lms.core.settings import Settings
from lms.fines import service
from lms.fines.models import Fee, Payment
from lms.fines.schemas import (
    BalanceOut,
    FeeKind,
    FeeOut,
    FeeStatus,
    PaymentIn,
    PaymentOut,
    WaiveIn,
    balance_out,
    fee_out,
    payment_out,
)
from lms.members.service import get_member_or_404

router = APIRouter(tags=["fines"])

_OWN_FEES_ONLY = "Only your own fees and payments can be accessed"


def _fee_list_stmt(
    *, member_id: int | None, status: str | None, kind: str | None, loan_id: int | None
) -> sa.Select[tuple[Fee]]:
    """Fees in creation order, optionally filtered by member, status, kind and loan (LIB-FEE-08)."""
    stmt = sa.select(Fee).order_by(Fee.created_on, Fee.id)
    if member_id is not None:
        stmt = stmt.where(Fee.member_id == member_id)
    if status is not None:
        stmt = stmt.where(Fee.status == status)
    if kind is not None:
        stmt = stmt.where(Fee.kind == kind)
    if loan_id is not None:
        stmt = stmt.where(Fee.loan_id == loan_id)
    return stmt


def _payment_stmt(member_id: int) -> sa.Select[tuple[Payment]]:
    """The payments of a member in the order they were made."""
    return sa.select(Payment).where(Payment.member_id == member_id).order_by(Payment.paid_at, Payment.id)


def _payment_with_allocations(db: Session, payment: Payment) -> PaymentOut:
    return payment_out(payment, service.payment_allocations(db, payment.id))


def _balance(db: Session, member_id: int, day: datetime.date, settings: Settings) -> BalanceOut:
    """The member's outstanding fees plus the late fees accrued up to ``day``."""
    return balance_out(
        service.outstanding_fees(db, member_id),
        service.accrued_late_fees(db, member_id, day, settings.holidays),
    )


@router.get("/members/{member_id}/fees", response_model=Page[FeeOut])
def list_member_fees(
    member_id: MemberId,
    db: SessionDep,
    principal: CurrentPrincipal,
    page: PageDep,
    status: Annotated[FeeStatus | None, Query()] = None,
    kind: Annotated[FeeKind | None, Query()] = None,
    loan_id: Annotated[int | None, Query()] = None,
) -> Page[FeeOut]:
    member = get_member_or_404(db, member_id)
    ensure_own_or_staff(principal, member.id, _OWN_FEES_ONLY)
    stmt = _fee_list_stmt(member_id=member.id, status=status, kind=kind, loan_id=loan_id)
    return paginate(db, stmt, page, fee_out)


@router.get("/fees", response_model=Page[FeeOut])
def list_fees(
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    member_id: Annotated[int | None, Query()] = None,
    status: Annotated[FeeStatus | None, Query()] = None,
    kind: Annotated[FeeKind | None, Query()] = None,
    loan_id: Annotated[int | None, Query()] = None,
) -> Page[FeeOut]:
    stmt = _fee_list_stmt(member_id=member_id, status=status, kind=kind, loan_id=loan_id)
    return paginate(db, stmt, page, fee_out)


@router.get("/members/{member_id}/balance", response_model=BalanceOut)
def get_balance(member_id: MemberId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> BalanceOut:
    member = get_member_or_404(db, member_id)
    ensure_own_or_staff(principal, member.id, _OWN_FEES_ONLY)
    return _balance(db, member.id, today_of(request), settings_of(request))


@router.post("/members/{member_id}/payments", response_model=PaymentOut, status_code=201)
def record_payment(
    member_id: MemberId, body: PaymentIn, request: Request, db: SessionDep, staff: StaffOnly
) -> PaymentOut:
    now = now_of(request)
    member = get_member_or_404(db, member_id)
    payment, allocations = service.record_payment(db, now, staff.user, member.id, body.amount, body.method)
    return payment_out(payment, allocations)


@router.get("/members/{member_id}/payments", response_model=Page[PaymentOut])
def list_member_payments(
    member_id: MemberId, db: SessionDep, principal: CurrentPrincipal, page: PageDep
) -> Page[PaymentOut]:
    member = get_member_or_404(db, member_id)
    ensure_own_or_staff(principal, member.id, _OWN_FEES_ONLY)
    return paginate(db, _payment_stmt(member.id), page, partial(_payment_with_allocations, db))


@router.post("/fees/{fee_id}/waive", response_model=FeeOut)
def waive_fee(fee_id: FeeId, body: WaiveIn, request: Request, db: SessionDep, admin: AdminOnly) -> FeeOut:
    now = now_of(request)
    fee = service.get_fee_or_404(db, fee_id)
    return fee_out(service.waive_fee(db, now, admin.user, fee, body.reason))
