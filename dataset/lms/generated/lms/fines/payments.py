"""Recording payments and allocating them to fees (LIB-FEE-05, LIB-FEE-06)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.core.errors import Conflict
from lms.core.money import ZERO, format_amount
from lms.fines.amounts import outstanding_fees
from lms.fines.models import Fee, Payment, PaymentAllocation
from lms.notifications.service import notify_payment_received


def _allocate(db: Session, payment: Payment, member_id: int) -> list[tuple[int, Decimal]]:
    """Apply the payment to the member's open fees, oldest first; returns ``(fee_id, share)`` pairs."""
    open_fees = db.scalars(
        sa.select(Fee).where(Fee.member_id == member_id, Fee.status == "open").order_by(Fee.created_on, Fee.id)
    )
    remaining = payment.amount
    allocations: list[tuple[int, Decimal]] = []
    for fee in open_fees:
        if remaining <= ZERO:
            break
        share = min(remaining, fee.outstanding)
        fee.paid_amount += share
        if fee.paid_amount == fee.amount:
            fee.status = "paid"
        remaining -= share
        allocations.append((fee.id, share))
        db.add(PaymentAllocation(payment_id=payment.id, fee_id=fee.id, position=len(allocations), amount=share))
    return allocations


def record_payment(
    db: Session,
    now: datetime.datetime,
    actor: User,
    member_id: int,
    amount: Decimal,
    method: str,
) -> tuple[Payment, list[tuple[int, Decimal]]]:
    """LIB-FEE-05, LIB-FEE-06. ``amount`` is already known to be greater than zero."""
    outstanding = outstanding_fees(db, member_id)
    if amount > outstanding:
        raise Conflict(
            "The payment exceeds the outstanding fees",
            code="PAYMENT_EXCEEDS_BALANCE",
            details={"outstanding_fees": format_amount(outstanding)},
        )
    payment = Payment(member_id=member_id, amount=amount, method=method, received_by=actor.id, paid_at=now)
    db.add(payment)
    db.flush()

    allocations = _allocate(db, payment, member_id)
    db.flush()
    record(
        db,
        at=now,
        event="payment_received",
        actor_user_id=actor.id,
        entity_type="payment",
        entity_id=payment.id,
        details={
            "member_id": member_id,
            "amount": format_amount(amount),
            "method": method,
            "allocations": [{"fee_id": f, "amount": format_amount(a)} for f, a in allocations],
        },
    )
    notify_payment_received(db, now, member_id, amount)
    return payment, allocations


def payment_allocations(db: Session, payment_id: int) -> list[tuple[int, Decimal]]:
    rows = db.execute(
        sa.select(PaymentAllocation.fee_id, PaymentAllocation.amount)
        .where(PaymentAllocation.payment_id == payment_id)
        .order_by(PaymentAllocation.position)
    )
    return [(fee_id, amount) for fee_id, amount in rows]
