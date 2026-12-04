"""Digital resource, license, loan, hold and session models (section 25.1)."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from lms.core.db import Base
from lms.core.money import MoneyType
from lms.core.timeutil import TZDateTime
from lms.digital.rules import (
    HOLD_ACTIVE_STATUSES,
    HOLD_CANCELLED,
    HOLD_EXPIRED,
    HOLD_FULFILLED,
    HOLD_READY,
    HOLD_WAITING,
    LICENSE_ACTIVE,
    LICENSE_CANCELLED,
    LICENSE_ENDED,
    LICENSE_PENDING,
    LOAN_EXPIRED,
    LOAN_OPEN,
    LOAN_RETURNED,
)


class DigitalResource(Base):
    __tablename__ = "digital_resources"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(sa.String(10), index=True)
    title: Mapped[str] = mapped_column(sa.String(200))
    # Normalized title (LIB-COM-30): the ordering key.
    title_key: Mapped[str] = mapped_column(sa.String(200), index=True)
    provider: Mapped[str] = mapped_column(sa.String(100))
    book_id: Mapped[int | None] = mapped_column(sa.ForeignKey("books.id"), default=None, index=True)
    loan_days: Mapped[int | None] = mapped_column(default=None)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)


class DigitalLicense(Base):
    __tablename__ = "digital_licenses"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    resource_id: Mapped[int] = mapped_column(sa.ForeignKey("digital_resources.id"), index=True)
    model: Mapped[str] = mapped_column(sa.String(12))
    copies: Mapped[int]
    starts_on: Mapped[datetime.date] = mapped_column(sa.Date)
    ends_on: Mapped[datetime.date | None] = mapped_column(sa.Date, default=None)
    cost: Mapped[Decimal] = mapped_column(MoneyType)
    order_id: Mapped[int | None] = mapped_column(sa.ForeignKey("purchase_orders.id"), default=None, index=True)
    cancelled_on: Mapped[datetime.date | None] = mapped_column(sa.Date, default=None)

    def counts_on(self, day: datetime.date) -> bool:
        """The license counts on ``day`` (25.1)."""
        return (
            self.starts_on <= day
            and (self.ends_on is None or day <= self.ends_on)
            and (self.cancelled_on is None or day < self.cancelled_on)
        )

    def status_on(self, today: datetime.date) -> str:
        if self.cancelled_on is not None:
            return LICENSE_CANCELLED
        if today < self.starts_on:
            return LICENSE_PENDING
        if self.ends_on is not None and self.ends_on < today:
            return LICENSE_ENDED
        return LICENSE_ACTIVE


class DigitalLoan(Base):
    __tablename__ = "digital_loans"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    resource_id: Mapped[int] = mapped_column(sa.ForeignKey("digital_resources.id"), index=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    hold_id: Mapped[int | None] = mapped_column(sa.ForeignKey("digital_holds.id"), default=None)
    borrowed_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    due_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    renewed: Mapped[bool] = mapped_column(default=False)
    renewed_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    status: Mapped[str] = mapped_column(sa.String(10), default=LOAN_OPEN, index=True)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)

    def is_active(self, now: datetime.datetime) -> bool:
        """An ``open`` loan before its ``due_at`` (25.1)."""
        return self.status == LOAN_OPEN and now < self.due_at

    def _has_run_out(self, now: datetime.datetime) -> bool:
        """An ``open`` loan whose ``due_at`` has been reached (it is shown as ``expired``)."""
        return self.status == LOAN_OPEN and not self.is_active(now)

    def effective_status(self, now: datetime.datetime) -> str:
        return LOAN_EXPIRED if self._has_run_out(now) else self.status

    def effective_ended_at(self, now: datetime.datetime) -> datetime.datetime | None:
        return self.due_at if self._has_run_out(now) else self.ended_at

    def mark_returned(self, now: datetime.datetime) -> None:
        self.status = LOAN_RETURNED
        self.ended_at = now

    def mark_expired(self) -> None:
        """The loan ended by itself: it ended at its ``due_at``."""
        self.status = LOAN_EXPIRED
        self.ended_at = self.due_at


class DigitalHold(Base):
    __tablename__ = "digital_holds"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    resource_id: Mapped[int] = mapped_column(sa.ForeignKey("digital_resources.id"), index=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    status: Mapped[str] = mapped_column(sa.String(10), default=HOLD_WAITING, index=True)
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    ready_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    ready_until: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    closed_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    cancel_reason: Mapped[str | None] = mapped_column(sa.String(30), default=None)

    def is_lapsed(self, now: datetime.datetime) -> bool:
        """A ``ready`` hold past its ``ready_until`` (25.1)."""
        return self.status == HOLD_READY and self.ready_until is not None and now > self.ready_until

    def is_kept(self, now: datetime.datetime) -> bool:
        return self.status == HOLD_READY and not self.is_lapsed(now)

    def is_active(self, now: datetime.datetime) -> bool:
        """A ``waiting`` hold or a ``ready`` hold that has not lapsed: it can be cancelled."""
        return self.status in HOLD_ACTIVE_STATUSES and not self.is_lapsed(now)

    def mark_ready(self, now: datetime.datetime, keep: datetime.timedelta) -> datetime.datetime:
        """Keep a copy for the member for ``keep``; returns the ``ready_until`` moment."""
        self.status = HOLD_READY
        self.ready_at = now
        ready_until = now + keep
        self.ready_until = ready_until
        return ready_until

    def mark_fulfilled(self, now: datetime.datetime) -> None:
        self.status = HOLD_FULFILLED
        self.closed_at = now

    def mark_expired(self, now: datetime.datetime) -> None:
        self.status = HOLD_EXPIRED
        self.closed_at = now

    def mark_cancelled(self, now: datetime.datetime, reason: str) -> None:
        self.status = HOLD_CANCELLED
        self.closed_at = now
        self.cancel_reason = reason


class DigitalSession(Base):
    __tablename__ = "digital_sessions"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    resource_id: Mapped[int] = mapped_column(sa.ForeignKey("digital_resources.id"), index=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    started_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    expires_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    closed_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)

    def is_open(self, now: datetime.datetime) -> bool:
        return self.closed_at is None and now < self.expires_at

    def close(self, now: datetime.datetime) -> None:
        self.closed_at = now
