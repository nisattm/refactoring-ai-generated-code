"""Hooks and figures of the access package used by other modules (members, branches): card lookup, what
happens to cards and visits when a membership is renewed or a member is deactivated, whether a branch is in
use, and the access summary of a member. It also holds the date window helpers that the reports share.

Imports only models, schemas and the audit log, so that the other modules can use it without import cycles."""

from __future__ import annotations

import datetime
import re
from typing import TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.models import (
    CARD_ACTIVE,
    CARD_NO_DIGITS,
    CARD_NO_PREFIX,
    CARD_REVOKED,
    CLOSED_BY_STAFF,
    PASS_UNUSED,
    Card,
    DayPass,
    Visit,
)
from lms.access.schemas import AccessSummaryOut
from lms.core.clock import LOCAL_TZ

_Row = TypeVar("_Row")

_CARD_NO = re.compile(rf"{re.escape(CARD_NO_PREFIX)}([0-9]{{{CARD_NO_DIGITS}}})")


# --- date windows -------------------------------------------------------------------------------------


def day_window(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The local time range from the start of ``first`` up to, but not including, the day after ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def month_window(day: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The local time range of the calendar month that contains ``day``."""
    first = day.replace(day=1)
    if first.month == 12:
        following = first.replace(year=first.year + 1, month=1)
    else:
        following = first.replace(month=first.month + 1)
    return day_window(first, following - datetime.timedelta(days=1))


# --- lookups ------------------------------------------------------------------------------------------


def find_card(db: Session, card_no: str) -> Card | None:
    """The card with this number, or ``None`` for an unknown or malformed number."""
    match = _CARD_NO.fullmatch(card_no)
    if match is None:
        return None
    return db.get(Card, int(match.group(1)))


def _newest(db: Session, stmt: sa.Select[tuple[_Row]], id_column: sa.ColumnElement[int]) -> _Row | None:
    """The row of the statement with the highest id, or ``None``."""
    return db.scalar(stmt.order_by(id_column.desc()).limit(1))


def active_card(db: Session, member_id: int) -> Card | None:
    stmt = sa.select(Card).where(Card.member_id == member_id, Card.status == CARD_ACTIVE)
    return _newest(db, stmt, Card.id)


def latest_card(db: Session, member_id: int) -> Card | None:
    return _newest(db, sa.select(Card).where(Card.member_id == member_id), Card.id)


def open_visit_of_member(db: Session, member_id: int) -> Visit | None:
    stmt = sa.select(Visit).where(Visit.member_id == member_id, Visit.is_open)
    return _newest(db, stmt, Visit.id)


# --- hooks for other modules ----------------------------------------------------------------------------


def on_membership_renewed(db: Session, member_id: int, valid_until: datetime.date) -> None:
    """The active card follows the renewal of the membership."""
    card = active_card(db, member_id)
    if card is not None:
        card.expires_on = valid_until


def on_member_deactivated(db: Session, now: datetime.datetime, member_id: int) -> None:
    """The active card is revoked and an open visit is ended."""
    card = active_card(db, member_id)
    if card is not None:
        card.end(CARD_REVOKED, now.date())
    visit = open_visit_of_member(db, member_id)
    if visit is not None:
        visit.close(now, CLOSED_BY_STAFF)
    db.flush()


def _someone_inside(db: Session, branch_id: int) -> bool:
    stmt = sa.select(Visit.id).where(Visit.branch_id == branch_id, Visit.is_open)
    return db.scalar(stmt.limit(1)) is not None


def _unused_pass_ahead(db: Session, branch_id: int, today: datetime.date) -> bool:
    stmt = sa.select(DayPass.id).where(
        DayPass.branch_id == branch_id, DayPass.status == PASS_UNUSED, DayPass.valid_on >= today
    )
    return db.scalar(stmt.limit(1)) is not None


def branch_in_use(db: Session, branch_id: int, today: datetime.date) -> bool:
    """Someone is inside or an ``unused`` day pass for today or later exists."""
    return _someone_inside(db, branch_id) or _unused_pass_ahead(db, branch_id, today)


def _count(db: Session, stmt: sa.Select[tuple[int]]) -> int:
    return db.scalar(stmt) or 0


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> AccessSummaryOut:
    """The latest card, the branch the member is in, and the number of visits this month."""
    card = latest_card(db, member_id)
    visit = open_visit_of_member(db, member_id)
    start, end = month_window(now.date())
    visits = _count(
        db,
        sa.select(sa.func.count())
        .select_from(Visit)
        .where(Visit.member_id == member_id, Visit.entered_at >= start, Visit.entered_at < end),
    )
    return AccessSummaryOut(
        card_no=card.card_no if card is not None else None,
        card_status=card.status if card is not None else None,
        inside_branch_id=visit.branch_id if visit is not None else None,
        visits_this_month=visits,
    )
