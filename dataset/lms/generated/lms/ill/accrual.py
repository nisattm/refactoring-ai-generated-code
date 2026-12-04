"""Late fees and overdue state of incoming requests (LIB-ILL-15, LIB-ILL-18, LIB-ILL-19).

Kept free of imports from other business modules so that module 7 (fines) can use it.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import ZERO, quantize
from lms.ill.models import IllOutgoing, IllRequest
from lms.ill.rules import ON_LOAN, SHIPPED

# --- overdue: incoming requests -----------------------------------------------------


def is_overdue(request: IllRequest, today: datetime.date) -> bool:
    return request.is_overdue_on(today)


def overdue_clause(today: datetime.date) -> Any:
    """SQL form of ``is_overdue``."""
    return sa.and_(IllRequest.status == ON_LOAN, IllRequest.due_on < today)


def overdue_requests(db: Session, member_id: int, today: datetime.date) -> list[IllRequest]:
    stmt = sa.select(IllRequest).where(IllRequest.member_id == member_id, overdue_clause(today)).order_by(IllRequest.id)
    return list(db.scalars(stmt))


def count_overdue(db: Session, member_id: int, today: datetime.date) -> int:
    stmt = sa.select(sa.func.count()).select_from(IllRequest).where(
        IllRequest.member_id == member_id, overdue_clause(today)
    )
    return db.scalar(stmt) or 0


# --- overdue: outgoing requests -----------------------------------------------------


def outgoing_overdue(outgoing: IllOutgoing, today: datetime.date) -> bool:
    return outgoing.is_overdue_on(today)


def outgoing_overdue_clause(today: datetime.date) -> Any:
    """SQL form of ``outgoing_overdue``."""
    return sa.and_(IllOutgoing.status == SHIPPED, IllOutgoing.due_on < today)


# --- late fees --------------------------------------------------------------------


def _cap(fee: Decimal, cap: Decimal | None) -> Decimal:
    """``fee``, at most ``cap`` when there is one."""
    return fee if cap is None else min(fee, cap)


def late_fee_on(request: IllRequest, returned_on: datetime.date) -> Decimal:
    """LIB-ILL-18: days late × the stored daily fee, at most the replacement cost; zero when not late."""
    if request.due_on is None or returned_on <= request.due_on:
        return ZERO
    days = (returned_on - request.due_on).days
    return _cap(quantize(days * (request.stored_daily_late_fee or ZERO)), request.replacement_cost)


def accrued_late_fee(request: IllRequest, today: datetime.date) -> Decimal:
    """The late fee the request would get if returned today; zero unless it is overdue."""
    return late_fee_on(request, today) if is_overdue(request, today) else ZERO


def accrued_ill_late_fees(db: Session, member_id: int, today: datetime.date) -> Decimal:
    """Sum of the late fees the member's overdue incoming requests would get if returned today (LIB-ILL-19)."""
    return sum((late_fee_on(r, today) for r in overdue_requests(db, member_id, today)), ZERO)


def returned_late(request: IllRequest) -> bool:
    """The request was returned after its due date."""
    return request.returned_on is not None and request.due_on is not None and request.returned_on > request.due_on
