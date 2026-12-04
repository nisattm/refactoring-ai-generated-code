"""Creating and waiving fees (LIB-FEE-02 to LIB-FEE-04, LIB-FEE-07)."""

from __future__ import annotations

import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.core.errors import Conflict, NotFound
from lms.core.money import ZERO, format_amount
from lms.fines.models import Fee
from lms.notifications.service import notify_fee_created, notify_fee_waived

LOST_PROCESSING_FEE = Decimal("25.00")

# Source references of a fee that are only written to the audit entry when set.
_OPTIONAL_SOURCE_FIELDS = (
    "ill_request_id",
    "event_registration_id",
    "reserve_loan_id",
    "card_id",
    "print_job_id",
)


def get_fee_or_404(db: Session, fee_id: int) -> Fee:
    fee = db.get(Fee, fee_id)
    if fee is None:
        raise NotFound(f"Fee {fee_id} does not exist", details={"resource": "fee", "id": fee_id})
    return fee


def _fee_created_details(fee: Fee) -> dict[str, object]:
    details: dict[str, object] = {
        "member_id": fee.member_id,
        "loan_id": fee.loan_id,
        "room_booking_id": fee.room_booking_id,
        "equipment_loan_id": fee.equipment_loan_id,
        "kind": fee.kind,
        "amount": format_amount(fee.amount),
    }
    for name in _OPTIONAL_SOURCE_FIELDS:
        value = getattr(fee, name)
        if value is not None:
            details[name] = value
    return details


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
        status="open",
        created_on=now.date(),
    )
    db.add(fee)
    db.flush()
    record(
        db,
        at=now,
        event="fee_created",
        actor_user_id=actor.id,
        entity_type="fee",
        entity_id=fee.id,
        details=_fee_created_details(fee),
    )
    notify_fee_created(db, now, fee)
    return fee


def waive_fee(db: Session, now: datetime.datetime, actor: User, fee: Fee, reason: str) -> Fee:
    """LIB-FEE-07: the outstanding part is waived; amounts already paid stay paid."""
    if fee.status != "open":
        raise Conflict("The fee is not open", code="FEE_NOT_OPEN", details={"id": fee.id, "status": fee.status})
    waived_amount = fee.outstanding
    fee.status = "waived"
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
