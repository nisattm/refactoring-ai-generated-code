"""Donor, donation, donation item and receiving models."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from lms.core.db import Base
from lms.core.money import MoneyType
from lms.core.text import normalize
from lms.core.timeutil import TZDateTime
from lms.donations.rules import (
    DECISION_PENDING,
    OPEN_STATUSES,
    PENDING_RECEIVE_STATUSES,
    STATUS_CANCELLED,
    STATUS_OFFERED,
)


class Donor(Base):
    __tablename__ = "donors"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(sa.String(15))
    name: Mapped[str] = mapped_column(sa.String(200))
    # Normalized name (case-insensitive comparison key): the ordering and search key. Set it with ``set_name``.
    name_key: Mapped[str] = mapped_column(sa.String(200), index=True)
    email: Mapped[str | None] = mapped_column(sa.String(254), default=None)
    # Normalized e-mail (case-insensitive comparison key): the uniqueness key. Set it with ``set_email``.
    email_key: Mapped[str | None] = mapped_column(sa.String(254), unique=True, default=None)
    phone: Mapped[str | None] = mapped_column(sa.String(40), default=None)
    member_id: Mapped[int | None] = mapped_column(sa.ForeignKey("members.id"), unique=True, default=None)
    anonymous: Mapped[bool] = mapped_column(default=False)
    is_active: Mapped[bool] = mapped_column(default=True)
    merged_into_id: Mapped[int | None] = mapped_column(sa.ForeignKey("donors.id"), default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)

    def set_name(self, name: str) -> None:
        """Set the name together with its key, so that the key never goes stale."""
        self.name = name
        self.name_key = normalize(name)

    def set_email(self, email: str | None) -> None:
        """Set the e-mail address together with its uniqueness key."""
        self.email = email
        self.email_key = normalize(email) if email is not None else None


class Donation(Base):
    __tablename__ = "donations"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    donor_id: Mapped[int] = mapped_column(sa.ForeignKey("donors.id"), index=True)
    branch_id: Mapped[int] = mapped_column(sa.ForeignKey("branches.id"), index=True)
    status: Mapped[str] = mapped_column(sa.String(20), default=STATUS_OFFERED, index=True)
    note: Mapped[str] = mapped_column(sa.String(500), default="")
    offered_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    received_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    expected_by: Mapped[datetime.date | None] = mapped_column(sa.Date, default=None)
    cancel_reason: Mapped[str | None] = mapped_column(sa.String(30), default=None)
    receipt_no: Mapped[str | None] = mapped_column(sa.String(20), default=None)

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    @property
    def is_pending_receive(self) -> bool:
        """Whether accepted items of the donation can still be received."""
        return self.status in PENDING_RECEIVE_STATUSES

    def mark_cancelled(self, reason: str) -> None:
        self.status = STATUS_CANCELLED
        self.cancel_reason = reason


class DonationItem(Base):
    __tablename__ = "donation_items"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    donation_id: Mapped[int] = mapped_column(sa.ForeignKey("donations.id"), index=True)
    title: Mapped[str] = mapped_column(sa.String(300))
    author_text: Mapped[str] = mapped_column(sa.String(200), default="")
    isbn: Mapped[str | None] = mapped_column(sa.String(13), default=None)
    publication_year: Mapped[int]
    condition: Mapped[str] = mapped_column(sa.String(10))
    quantity: Mapped[int]
    decision: Mapped[str] = mapped_column(sa.String(10), default=DECISION_PENDING)
    decline_reason: Mapped[str | None] = mapped_column(sa.String(20), default=None)
    book_id: Mapped[int | None] = mapped_column(sa.ForeignKey("books.id"), index=True, default=None)
    accepted_quantity: Mapped[int | None] = mapped_column(default=None)
    estimated_value: Mapped[Decimal | None] = mapped_column(MoneyType, default=None)
    received_quantity: Mapped[int] = mapped_column(default=0)

    @property
    def accepted_count(self) -> int:
        """The accepted quantity of an accepted item; reviewing always sets it."""
        if self.accepted_quantity is None:
            raise RuntimeError(f"donation item {self.id} has no accepted quantity")
        return self.accepted_quantity

    @property
    def accepted_value(self) -> Decimal:
        """The estimated value per copy of an accepted item; reviewing always sets it."""
        if self.estimated_value is None:
            raise RuntimeError(f"donation item {self.id} has no estimated value")
        return self.estimated_value


class Receiving(Base):
    __tablename__ = "donation_receivings"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    donation_id: Mapped[int] = mapped_column(sa.ForeignKey("donations.id"), index=True)
    item_id: Mapped[int] = mapped_column(sa.ForeignKey("donation_items.id"), index=True)
    copies: Mapped[int]
    value: Mapped[Decimal] = mapped_column(MoneyType)
    received_on: Mapped[datetime.date] = mapped_column(sa.Date, index=True)
