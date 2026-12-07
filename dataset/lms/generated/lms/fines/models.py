"""Fee and payment models (section 11.1)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from lms.core.db import Base
from lms.core.money import ZERO, MoneyType
from lms.core.timeutil import TZDateTime

LATE_FEE_CAP = Decimal("100.00")
LOST_PROCESSING_FEE = Decimal("25.00")
BLOCKING_DEBT = Decimal("50.00")

FEE_OPEN = "open"
FEE_PAID = "paid"
FEE_WAIVED = "waived"


class Fee(Base):
    __tablename__ = "fees"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    loan_id: Mapped[int | None] = mapped_column(sa.ForeignKey("loans.id"), index=True, default=None)
    kind: Mapped[str] = mapped_column(sa.String(20))
    room_booking_id: Mapped[int | None] = mapped_column(sa.ForeignKey("room_bookings.id"), index=True, default=None)
    equipment_loan_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("equipment_loans.id"), index=True, default=None
    )
    ill_request_id: Mapped[int | None] = mapped_column(sa.ForeignKey("ill_requests.id"), index=True, default=None)
    event_registration_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("event_registrations.id", use_alter=True), index=True, default=None
    )
    reserve_loan_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("reserve_loans.id", use_alter=True), index=True, default=None
    )
    card_id: Mapped[int | None] = mapped_column(sa.ForeignKey("cards.id"), index=True, default=None)
    print_job_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("print_jobs.id", use_alter=True), index=True, default=None
    )
    amount: Mapped[Decimal] = mapped_column(MoneyType)
    paid_amount: Mapped[Decimal] = mapped_column(MoneyType, default=ZERO)
    status: Mapped[str] = mapped_column(sa.String(10), default=FEE_OPEN, index=True)
    created_on: Mapped[datetime.date] = mapped_column(sa.Date)
    waived_by: Mapped[int | None] = mapped_column(sa.ForeignKey("users.id"), default=None)
    waived_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    waive_reason: Mapped[str | None] = mapped_column(sa.String(500), default=None)

    @property
    def outstanding(self) -> Decimal:
        """``amount`` − ``paid_amount`` for open fees, zero otherwise (``FeeOut``)."""
        return self.amount - self.paid_amount if self.status == FEE_OPEN else ZERO


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(MoneyType)
    method: Mapped[str] = mapped_column(sa.String(10))
    received_by: Mapped[int] = mapped_column(sa.ForeignKey("users.id"))
    paid_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)


class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"

    payment_id: Mapped[int] = mapped_column(sa.ForeignKey("payments.id"), primary_key=True)
    fee_id: Mapped[int] = mapped_column(sa.ForeignKey("fees.id"), primary_key=True)
    position: Mapped[int]
    amount: Mapped[Decimal] = mapped_column(MoneyType)
