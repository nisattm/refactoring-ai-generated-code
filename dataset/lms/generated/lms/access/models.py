"""Card, access settings, visit, day pass, ban and denied scan models, with the names of their statuses."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column

from lms.access.rules import (
    CARD_NO_DIGITS,
    CARD_NO_PREFIX,
    DEFAULT_CAPACITY,
    DEFAULT_DAY_PASS_PRICE,
    DEFAULT_DAY_PASSES,
    DEFAULT_GUEST_ENTRY,
)
from lms.core.db import Base
from lms.core.money import MoneyType
from lms.core.timeutil import TZDateTime

# Card statuses. ``lost`` and ``damaged`` are the reasons a card can be reported for.
CARD_ACTIVE = "active"
CARD_LOST = "lost"
CARD_DAMAGED = "damaged"
CARD_EXPIRED = "expired"
CARD_REVOKED = "revoked"
CARD_STATUSES = (CARD_ACTIVE, CARD_LOST, CARD_DAMAGED, CARD_EXPIRED, CARD_REVOKED)

# Day pass statuses; a pass counts as sold (for the revenue) while it is used or unused.
PASS_UNUSED = "unused"
PASS_USED = "used"
PASS_CANCELLED = "cancelled"
PASS_STATUSES = (PASS_UNUSED, PASS_USED, PASS_CANCELLED)
PASS_SOLD_STATUSES = (PASS_USED, PASS_UNUSED)

# Ways a visit is closed: the person scanned out, staff closed it, or the branch closed for the day.
CLOSED_BY_EXIT = "exit"
CLOSED_BY_STAFF = "staff"
CLOSED_BY_CLOSING = "closing"

# Scan directions and the results of an accepted scan.
DIRECTION_IN = "in"
DIRECTION_OUT = "out"
DIRECTIONS = (DIRECTION_IN, DIRECTION_OUT)
RESULT_ENTERED = "entered"
RESULT_LEFT = "left"


class Card(Base):
    __tablename__ = "cards"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    status: Mapped[str] = mapped_column(sa.String(10), default=CARD_ACTIVE, index=True)
    issued_on: Mapped[datetime.date] = mapped_column(sa.Date)
    expires_on: Mapped[datetime.date] = mapped_column(sa.Date)
    replaces_id: Mapped[int | None] = mapped_column(default=None)
    fee_id: Mapped[int | None] = mapped_column(default=None)
    ended_on: Mapped[datetime.date | None] = mapped_column(sa.Date, default=None)

    @property
    def card_no(self) -> str:
        """The number prefix and the id padded to the fixed digit count, so numbers are given in order."""
        return f"{CARD_NO_PREFIX}{self.id:0{CARD_NO_DIGITS}d}"

    def end(self, status: str, day: datetime.date) -> None:
        """The card ends with this status on this day."""
        self.status = status
        self.ended_on = day


class AccessSettings(Base):
    __tablename__ = "access_settings"

    branch_id: Mapped[int] = mapped_column(sa.ForeignKey("branches.id"), primary_key=True)
    capacity: Mapped[int | None] = mapped_column(default=DEFAULT_CAPACITY)
    guest_entry: Mapped[bool] = mapped_column(default=DEFAULT_GUEST_ENTRY)
    day_passes: Mapped[bool] = mapped_column(default=DEFAULT_DAY_PASSES)
    day_pass_price: Mapped[Decimal] = mapped_column(MoneyType, default=DEFAULT_DAY_PASS_PRICE)


class DayPass(Base):
    __tablename__ = "day_passes"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(sa.String(40), unique=True)
    branch_id: Mapped[int] = mapped_column(sa.ForeignKey("branches.id"), index=True)
    visitor_name: Mapped[str] = mapped_column(sa.String(200))
    valid_on: Mapped[datetime.date] = mapped_column(sa.Date, index=True)
    price: Mapped[Decimal] = mapped_column(MoneyType)
    status: Mapped[str] = mapped_column(sa.String(10), default=PASS_UNUSED, index=True)
    sold_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    sold_by: Mapped[int] = mapped_column(sa.ForeignKey("users.id"))


class Visit(Base):
    __tablename__ = "visits"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    branch_id: Mapped[int] = mapped_column(sa.ForeignKey("branches.id"), index=True)
    member_id: Mapped[int | None] = mapped_column(sa.ForeignKey("members.id"), index=True, default=None)
    day_pass_id: Mapped[int | None] = mapped_column(sa.ForeignKey("day_passes.id"), index=True, default=None)
    card_id: Mapped[int | None] = mapped_column(sa.ForeignKey("cards.id"), default=None)
    entered_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    left_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, index=True, default=None)
    closed_by: Mapped[str | None] = mapped_column(sa.String(10), default=None)

    @property
    def minutes(self) -> int | None:
        if self.left_at is None:
            return None
        return int((self.left_at - self.entered_at).total_seconds() // 60)

    @hybrid_property
    def is_open(self) -> bool:
        """The person has not left yet. On the class this is the SQL clause ``left_at IS NULL``."""
        return self.left_at is None

    @is_open.inplace.expression
    @classmethod
    def _is_open_expression(cls) -> sa.ColumnElement[bool]:
        return cls.left_at.is_(None)

    def close(self, now: datetime.datetime, by: str) -> None:
        """End the visit at ``now``; ``by`` is one of the ``CLOSED_BY_*`` values."""
        self.left_at = now
        self.closed_by = by


class AccessBan(Base):
    __tablename__ = "access_bans"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(sa.ForeignKey("members.id"), index=True)
    reason: Mapped[str] = mapped_column(sa.String(200))
    starts_on: Mapped[datetime.date] = mapped_column(sa.Date)
    ends_on: Mapped[datetime.date] = mapped_column(sa.Date)
    lifted_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    created_by: Mapped[int] = mapped_column(sa.ForeignKey("users.id"))

    def in_force_on(self, day: datetime.date) -> bool:
        return self.lifted_at is None and self.starts_on <= day <= self.ends_on

    @classmethod
    def in_force_clause(cls, day: datetime.date) -> sa.ColumnElement[bool]:
        """The SQL form of ``in_force_on``: not lifted and ``starts_on`` <= day <= ``ends_on``."""
        return cls.overlap_clause(day, day)

    @classmethod
    def overlap_clause(cls, first: datetime.date, last: datetime.date) -> sa.ColumnElement[bool]:
        """Not lifted and the ban period touches the days from ``first`` to ``last``."""
        return sa.and_(cls.lifted_at.is_(None), cls.starts_on <= last, cls.ends_on >= first)


class AccessAlert(Base):
    """A scan with a lost card, shown to staff as an alert."""

    __tablename__ = "access_alerts"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[int] = mapped_column(sa.ForeignKey("cards.id"))
    branch_id: Mapped[int] = mapped_column(sa.ForeignKey("branches.id"))
    at: Mapped[datetime.datetime] = mapped_column(TZDateTime, index=True)


class DeniedScan(Base):
    """A refused entry scan with its error code, counted in the visits report."""

    __tablename__ = "access_denied_scans"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    branch_id: Mapped[int] = mapped_column(sa.ForeignKey("branches.id"), index=True)
    code: Mapped[str] = mapped_column(sa.String(40))
    card_id: Mapped[int | None] = mapped_column(default=None)
    day_pass_id: Mapped[int | None] = mapped_column(default=None)
    at: Mapped[datetime.datetime] = mapped_column(TZDateTime, index=True)
