"""Free pages, packs, daily pages and the payment of a job.

Imports only the models of this package, its rules, the ``Fee`` model of the fines module and core helpers, so that
other modules can use it without import cycles."""

from __future__ import annotations

import dataclasses
import datetime
from decimal import Decimal
from typing import NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.clock import LOCAL_TZ
from lms.core.money import ZERO, quantize
from lms.fines.models import Fee
from lms.printing.models import JOB_PRINTED, JOB_QUEUED, PrintJob, PrintPack
from lms.printing.rules import PRICE_BW, PRICE_COLOR, free_pages_of


def month_start(day: datetime.date) -> datetime.date:
    """The first day of the month of ``day``."""
    return day.replace(day=1)


def _next_month_start(day: datetime.date) -> datetime.date:
    if day.month == 12:
        return datetime.date(day.year + 1, 1, 1)
    return datetime.date(day.year, day.month + 1, 1)


def month_bounds(first: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The local month starting on ``first`` (its first day) as a half-open interval."""
    following = _next_month_start(first)
    return (
        datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ),
        datetime.datetime.combine(following, datetime.time.min, LOCAL_TZ),
    )


def day_bounds(day: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    start = datetime.datetime.combine(day, datetime.time.min, LOCAL_TZ)
    return start, start + datetime.timedelta(days=1)


def _scalar_int(db: Session, stmt: sa.Select) -> int:
    return int(db.scalar(stmt) or 0)


def _released_between_clauses(
    member_id: int, start: datetime.datetime, end: datetime.datetime
) -> tuple[sa.ColumnElement[bool], ...]:
    """The jobs of the member that were printed (released) in the half-open interval ``start`` to ``end``."""
    return (
        PrintJob.member_id == member_id,
        PrintJob.status == JOB_PRINTED,
        PrintJob.released_at >= start,
        PrintJob.released_at < end,
    )


def _released_between(
    member_id: int, start: datetime.datetime, end: datetime.datetime, *columns: sa.ColumnElement[int]
) -> sa.Select:
    return sa.select(*columns).where(*_released_between_clauses(member_id, start, end))


def free_pages_used(db: Session, member_id: int, first: datetime.date) -> int:
    """Free pages taken by the printed jobs released in the month starting on ``first``."""
    start, end = month_bounds(first)
    stmt = _released_between(member_id, start, end, sa.func.coalesce(sa.func.sum(PrintJob.free_pages), 0))
    return _scalar_int(db, stmt)


def free_pages_left(db: Session, member_id: int, membership_type: str, first: datetime.date) -> int:
    """The free pages of the membership type that are not used yet in the month; never below 0."""
    return max(0, free_pages_of(membership_type) - free_pages_used(db, member_id, first))


def pages_printed(db: Session, member_id: int, start: datetime.datetime, end: datetime.datetime) -> int:
    printed = sa.func.coalesce(sa.func.sum(PrintJob.printed_pages_clause()), 0)
    return _scalar_int(db, _released_between(member_id, start, end, printed))


def _queued_of(member_id: int) -> tuple[sa.ColumnElement[bool], ...]:
    return (PrintJob.member_id == member_id, PrintJob.status == JOB_QUEUED)


def queued_pages(db: Session, member_id: int) -> int:
    stmt = sa.select(sa.func.coalesce(sa.func.sum(PrintJob.printed_pages_clause()), 0)).where(*_queued_of(member_id))
    return _scalar_int(db, stmt)


def queued_count(db: Session, member_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(PrintJob).where(*_queued_of(member_id))
    return _scalar_int(db, stmt)


def pack_with_pages_clause() -> sa.ColumnElement[bool]:
    """A pack that has pages left."""
    return PrintPack.pages_left > 0


def packs_with_pages_count(db: Session, member_id: int) -> int:
    stmt = (
        sa.select(sa.func.count())
        .select_from(PrintPack)
        .where(PrintPack.member_id == member_id, pack_with_pages_clause())
    )
    return _scalar_int(db, stmt)


def packs_with_pages(db: Session, member_id: int) -> list[PrintPack]:
    """Packs with pages left, in the order they are used: ``bought_on``, then ``id``."""
    stmt = (
        sa.select(PrintPack)
        .where(PrintPack.member_id == member_id, pack_with_pages_clause())
        .order_by(PrintPack.bought_on, PrintPack.id)
    )
    return list(db.scalars(stmt))


def pack_pages_left(db: Session, member_id: int) -> int:
    stmt = sa.select(sa.func.coalesce(sa.func.sum(PrintPack.pages_left), 0)).where(PrintPack.member_id == member_id)
    return _scalar_int(db, stmt)


def amount_charged(db: Session, member_id: int, first: datetime.date) -> Decimal:
    """Printing fees of the printed jobs released in the month."""
    start, end = month_bounds(first)
    stmt = (
        sa.select(Fee.amount)
        .join(PrintJob, PrintJob.fee_id == Fee.id)
        .where(*_released_between_clauses(member_id, start, end))
    )
    return sum(db.scalars(stmt), ZERO)


class PackTake(NamedTuple):
    """The pages a job takes from one pack."""

    pack_id: int
    pages: int


@dataclasses.dataclass(frozen=True)
class Payment:
    """How the pages of a job are paid."""

    free_pages: int
    pack_pages: int
    charged_pages: int
    amount: Decimal
    packs: tuple[PackTake, ...]


def plan_payment(db: Session, member_id: int, membership_type: str, first: datetime.date, job: PrintJob) -> Payment:
    """Black-and-white pages of ``job`` are paid from the free pages left in the month starting on ``first``, then
    from the packs, then charged; color pages are always charged."""
    printed = job.printed_pages
    if job.color:
        return Payment(
            free_pages=0, pack_pages=0, charged_pages=printed, amount=quantize(PRICE_COLOR * printed), packs=()
        )
    free = min(printed, free_pages_left(db, member_id, membership_type, first))
    rest = printed - free
    taken: list[PackTake] = []
    for pack in packs_with_pages(db, member_id):
        if rest == 0:
            break
        part = min(rest, pack.pages_left)
        taken.append(PackTake(pack.id, part))
        rest -= part
    return Payment(
        free_pages=free,
        pack_pages=printed - free - rest,
        charged_pages=rest,
        amount=quantize(PRICE_BW * rest),
        packs=tuple(taken),
    )
