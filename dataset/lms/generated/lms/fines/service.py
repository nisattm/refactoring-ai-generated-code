"""Business logic of module 7: fees and payments (LIB-FEE-01 to LIB-FEE-11)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.core.calendar import working_days_between
from lms.core.errors import Conflict, NotFound
from lms.core.money import ZERO, format_amount, quantize
from lms.fines.models import (
    BLOCKING_DEBT,  # noqa: F401  (re-exported)
    FEE_OPEN,
    FEE_WAIVED,
    LATE_FEE_CAP,
    LOST_PROCESSING_FEE,  # noqa: F401  (re-exported)
    Fee,
    Payment,
    PaymentAllocation,
)
from lms.loans.models import Loan
from lms.notifications.service import notify_fee_created, notify_fee_waived, notify_payment_received


def _not_found(resource: str, resource_id: int, label: str) -> NotFound:
    return NotFound(f"{label} {resource_id} does not exist", details={"resource": resource, "id": resource_id})


def _record_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    entity_type: str,
    entity_id: int,
    details: dict,
) -> None:
    """Write the audit entry of ``event`` done by ``actor`` on one entity."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def get_fee_or_404(db: Session, fee_id: int) -> Fee:
    fee = db.get(Fee, fee_id)
    if fee is None:
        raise _not_found("fee", fee_id, "Fee")
    return fee


# --- amounts --------------------------------------------------------------------

# LIB-LOAN-10: late days are the working days between the due date and ``until``.
# Kept under this name because other modules import it from here.
late_days_between = working_days_between


def late_fee_amount(late_days: int, daily_fee: Decimal) -> Decimal:
    """LIB-FEE-02: ``min(late_days × daily_fee, 100.00)``, rounded once."""
    if late_days <= 0:
        return ZERO
    return quantize(min(late_days * daily_fee, LATE_FEE_CAP))


def accrued_late_fee(loan: Loan, today: datetime.date, holidays: Container[datetime.date]) -> Decimal:
    """LIB-FEE-02: the fee an open loan has accrued so far (``0.00`` while not overdue)."""
    return late_fee_amount(late_days_between(loan.due_date, today, holidays), loan.daily_fee)


def outstanding_fees(db: Session, member_id: int) -> Decimal:
    """Sum of ``outstanding`` of the member's open fees."""
    rows = db.execute(sa.select(Fee.amount, Fee.paid_amount).where(Fee.member_id == member_id, Fee.status == FEE_OPEN))
    return sum((amount - paid_amount for amount, paid_amount in rows), ZERO)


def accrued_late_fees(db: Session, member_id: int, today: datetime.date, holidays: Container[datetime.date]) -> Decimal:
    """Sum of ``accrued_late_fee`` of the member's open overdue loans."""
    loans = db.scalars(
        sa.select(Loan).where(Loan.member_id == member_id, Loan.status == "open", Loan.due_date < today)
    )
    return sum((accrued_late_fee(loan, today, holidays) for loan in loans), ZERO)


# --- fees -----------------------------------------------------------------------


def create_fee(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    member_id: int,
    loan_id: int | None,
    kind: str,
    amount: Decimal,
) -> Fee:
    """Create an open fee (LIB-FEE-02 to LIB-FEE-04). ``amount`` is already rounded."""
    fee = Fee(
        member_id=member_id,
        loan_id=loan_id,
        kind=kind,
        amount=amount,
        paid_amount=ZERO,
        status=FEE_OPEN,
        created_on=now.date(),
    )
    db.add(fee)
    db.flush()
    _record_event(
        db,
        now,
        actor,
        "fee_created",
        "fee",
        fee.id,
        {"member_id": member_id, "loan_id": loan_id, "kind": kind, "amount": format_amount(amount)},
    )
    notify_fee_created(db, now, fee)
    return fee


def _check_payment_within_balance(db: Session, member_id: int, amount: Decimal) -> None:
    """LIB-FEE-05: a payment may not exceed the member's outstanding fees."""
    outstanding = outstanding_fees(db, member_id)
    if amount > outstanding:
        raise Conflict(
            "The payment exceeds the outstanding fees",
            code="PAYMENT_EXCEEDS_BALANCE",
            details={"outstanding_fees": format_amount(outstanding)},
        )


def _allocate_to_open_fees(db: Session, payment: Payment) -> list[tuple[int, Decimal]]:
    """LIB-FEE-06: spread the payment over the open fees, oldest first; return ``(fee_id, share)`` pairs."""
    open_fees = db.scalars(
        sa.select(Fee)
        .where(Fee.member_id == payment.member_id, Fee.status == FEE_OPEN)
        .order_by(Fee.created_on, Fee.id)
    )
    remaining = payment.amount
    allocations: list[tuple[int, Decimal]] = []
    for fee in open_fees:
        if remaining <= ZERO:
            break
        share = min(remaining, fee.outstanding)
        fee.apply_payment(share)
        remaining -= share
        allocations.append((fee.id, share))
        db.add(PaymentAllocation(payment_id=payment.id, fee_id=fee.id, position=len(allocations), amount=share))
    db.flush()
    return allocations


def _record_payment_audit(
    db: Session,
    now: datetime.datetime,
    actor: User,
    payment: Payment,
    allocations: list[tuple[int, Decimal]],
) -> None:
    _record_event(
        db,
        now,
        actor,
        "payment_received",
        "payment",
        payment.id,
        {
            "member_id": payment.member_id,
            "amount": format_amount(payment.amount),
            "method": payment.method,
            "allocations": [{"fee_id": f, "amount": format_amount(a)} for f, a in allocations],
        },
    )


def record_payment(
    db: Session,
    now: datetime.datetime,
    actor: User,
    member_id: int,
    amount: Decimal,
    method: str,
) -> tuple[Payment, list[tuple[int, Decimal]]]:
    """LIB-FEE-05, LIB-FEE-06. ``amount`` is already known to be greater than zero."""
    _check_payment_within_balance(db, member_id, amount)
    payment = Payment(member_id=member_id, amount=amount, method=method, received_by=actor.id, paid_at=now)
    db.add(payment)
    db.flush()
    allocations = _allocate_to_open_fees(db, payment)
    _record_payment_audit(db, now, actor, payment, allocations)
    notify_payment_received(db, now, member_id, amount)
    return payment, allocations


def payment_allocations(db: Session, payment_id: int) -> list[tuple[int, Decimal]]:
    rows = db.execute(
        sa.select(PaymentAllocation.fee_id, PaymentAllocation.amount)
        .where(PaymentAllocation.payment_id == payment_id)
        .order_by(PaymentAllocation.position)
    )
    return [(fee_id, amount) for fee_id, amount in rows]


def waive_fee(db: Session, now: datetime.datetime, actor: User, fee: Fee, reason: str) -> Fee:
    """LIB-FEE-07: the outstanding part is waived; amounts already paid stay paid."""
    if fee.status != FEE_OPEN:
        raise Conflict("The fee is not open", code="FEE_NOT_OPEN", details={"id": fee.id, "status": fee.status})
    waived_amount = fee.outstanding
    fee.status = FEE_WAIVED
    fee.waived_by = actor.id
    fee.waived_at = now
    fee.waive_reason = reason
    _record_event(
        db,
        now,
        actor,
        "fee_waived",
        "fee",
        fee.id,
        {"member_id": fee.member_id, "reason": reason, "waived_amount": format_amount(waived_amount)},
    )
    notify_fee_waived(db, now, fee, waived_amount)
    return fee
