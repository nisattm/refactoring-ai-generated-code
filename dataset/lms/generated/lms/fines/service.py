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
from lms.courses.accrual import accrued_reserve_late_fees
from lms.equipment.accrual import accrued_equipment_late_fees
from lms.fines.models import STATUS_OPEN, STATUS_PAID, STATUS_WAIVED, Fee, Payment, PaymentAllocation
from lms.ill.accrual import accrued_ill_late_fees
from lms.loans.models import Loan
from lms.notifications.service import notify_fee_created, notify_fee_waived, notify_payment_received

LATE_FEE_CAP = Decimal("100.00")
LOST_PROCESSING_FEE = Decimal("25.00")


def get_fee_or_404(db: Session, fee_id: int) -> Fee:
    fee = db.get(Fee, fee_id)
    if fee is None:
        raise NotFound(f"Fee {fee_id} does not exist", details={"resource": "fee", "id": fee_id})
    return fee


# --- amounts --------------------------------------------------------------------


def late_days_between(due_date: datetime.date, until: datetime.date, holidays: Container[datetime.date]) -> int:
    """LIB-LOAN-10: working days between the due date and ``until``."""
    return working_days_between(due_date, until, holidays)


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
    fees = db.scalars(sa.select(Fee).where(Fee.member_id == member_id, Fee.status == STATUS_OPEN))
    return sum((f.outstanding for f in fees), ZERO)


def accrued_late_fees(db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    """Sum of ``accrued_late_fee`` of the member's open overdue loans, including the open overdue
    equipment loans (LIB-EQ-14), the overdue incoming interlibrary requests (LIB-ILL-19) and the overdue
    reserve loans (LIB-CRS-36)."""
    today = now.date()
    loans = db.scalars(
        sa.select(Loan).where(Loan.member_id == member_id, Loan.status == "open", Loan.due_date < today)
    )
    books = sum((accrued_late_fee(loan, today, holidays) for loan in loans), ZERO)
    return (
        books
        + accrued_equipment_late_fees(db, member_id, now)
        + accrued_ill_late_fees(db, member_id, today)
        + accrued_reserve_late_fees(db, member_id, now)
    )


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
    room_booking_id: int | None = None,
    equipment_loan_id: int | None = None,
    ill_request_id: int | None = None,
    event_registration_id: int | None = None,
    reserve_loan_id: int | None = None,
    card_id: int | None = None,
    print_job_id: int | None = None,
) -> Fee:
    """Create an open fee (LIB-FEE-02 to LIB-FEE-04). ``amount`` is already rounded."""
    fee = Fee(
        member_id=member_id,
        loan_id=loan_id,
        kind=kind,
        room_booking_id=room_booking_id,
        equipment_loan_id=equipment_loan_id,
        ill_request_id=ill_request_id,
        event_registration_id=event_registration_id,
        reserve_loan_id=reserve_loan_id,
        card_id=card_id,
        print_job_id=print_job_id,
        amount=amount,
        paid_amount=ZERO,
        status=STATUS_OPEN,
        created_on=now.date(),
    )
    db.add(fee)
    db.flush()
    optional_links = {
        "ill_request_id": ill_request_id,
        "event_registration_id": event_registration_id,
        "reserve_loan_id": reserve_loan_id,
        "card_id": card_id,
        "print_job_id": print_job_id,
    }
    details: dict[str, object] = {
        "member_id": member_id,
        "loan_id": loan_id,
        "room_booking_id": room_booking_id,
        "equipment_loan_id": equipment_loan_id,
        "kind": kind,
        "amount": format_amount(amount),
        **{key: value for key, value in optional_links.items() if value is not None},
    }
    record(
        db,
        at=now,
        event="fee_created",
        actor_user_id=actor.id,
        entity_type="fee",
        entity_id=fee.id,
        details=details,
    )
    notify_fee_created(db, now, fee)
    return fee


def _allocate_payment(db: Session, payment: Payment) -> list[tuple[int, Decimal]]:
    """LIB-FEE-06: apply the payment to the member's open fees, oldest first."""
    open_fees = db.scalars(
        sa.select(Fee)
        .where(Fee.member_id == payment.member_id, Fee.status == STATUS_OPEN)
        .order_by(Fee.created_on, Fee.id)
    )
    remaining = payment.amount
    allocations: list[tuple[int, Decimal]] = []
    for fee in open_fees:
        if remaining <= ZERO:
            break
        share = min(remaining, fee.outstanding)
        fee.paid_amount += share
        if fee.paid_amount == fee.amount:
            fee.status = STATUS_PAID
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

    allocations = _allocate_payment(db, payment)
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
    """The ``(fee_id, amount)`` pairs of a payment in allocation order."""
    rows = db.execute(
        sa.select(PaymentAllocation.fee_id, PaymentAllocation.amount)
        .where(PaymentAllocation.payment_id == payment_id)
        .order_by(PaymentAllocation.position)
    )
    return [(fee_id, amount) for fee_id, amount in rows]


def waive_fee(db: Session, now: datetime.datetime, actor: User, fee: Fee, reason: str) -> Fee:
    """LIB-FEE-07: the outstanding part is waived; amounts already paid stay paid."""
    if fee.status != STATUS_OPEN:
        raise Conflict("The fee is not open", code="FEE_NOT_OPEN", details={"id": fee.id, "status": fee.status})
    waived_amount = fee.outstanding
    fee.status = STATUS_WAIVED
    fee.waived_by = actor.id
    fee.waived_at = now
    fee.waive_reason = reason
    record(
        db,
        at=now,
        event="fee_waived",
        actor_user_id=actor.id,
        entity_type="fee",
        entity_id=fee.id,
        details={"member_id": fee.member_id, "reason": reason, "waived_amount": format_amount(waived_amount)},
    )
    notify_fee_waived(db, now, fee, waived_amount)
    return fee
