"""Hooks and figures of cards and building access used by other modules (members, branches), and the
date-window helpers shared with the report.

Imports only models, schemas and the audit log, so that the other modules can use it without import cycles."""

from __future__ import annotations

import datetime
import re
from typing import TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.models import (
    CARD_ACTIVE,
    CARD_REVOKED,
    CLOSED_BY_STAFF,
    PASS_UNUSED,
    Card,
    DayPass,
    Visit,
)
from lms.access.rules import CARD_NO_DIGITS, CARD_NO_PREFIX
from lms.access.schemas import AccessSummaryOut
from lms.core.clock import LOCAL_TZ

T = TypeVar("T")

_CARD_NO = re.compile(rf"{re.escape(CARD_NO_PREFIX)}([0-9]{{{CARD_NO_DIGITS}}})")


def _midnight(day: datetime.date) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time.min, LOCAL_TZ)


def day_window(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The half-open range ``[start, end)`` of local time that covers the days ``first`` to ``last``."""
    return _midnight(first), _midnight(last + datetime.timedelta(days=1))


def month_window(day: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The half-open range of local time that covers the whole month of ``day``."""
    first = day.replace(day=1)
    if first.month == 12:
        following = first.replace(year=first.year + 1, month=1)
    else:
        following = first.replace(month=first.month + 1)
    return _midnight(first), _midnight(following)


def find_card(db: Session, card_no: str) -> Card | None:
    """The card with this number, or ``None`` for an unknown or malformed number."""
    match = _CARD_NO.fullmatch(card_no)
    if match is None:
        return None
    return db.get(Card, int(match.group(1)))


def _latest(db: Session, stmt: sa.Select[tuple[T]]) -> T | None:
    """The first row of a statement that is already ordered newest first."""
    return db.scalar(stmt.limit(1))


def active_card(db: Session, member_id: int) -> Card | None:
    return _latest(
        db,
        sa.select(Card).where(Card.member_id == member_id, Card.status == CARD_ACTIVE).order_by(Card.id.desc()),
    )


def latest_card(db: Session, member_id: int) -> Card | None:
    return _latest(db, sa.select(Card).where(Card.member_id == member_id).order_by(Card.id.desc()))


def open_visit_of_member(db: Session, member_id: int) -> Visit | None:
    return _latest(db, sa.select(Visit).where(Visit.member_id == member_id, Visit.is_open).order_by(Visit.id.desc()))


def on_membership_renewed(db: Session, member_id: int, valid_until: datetime.date) -> None:
    """The active card follows the renewal of the membership."""
    card = active_card(db, member_id)
    if card is not None:
        card.expires_on = valid_until


def on_member_deactivated(db: Session, now: datetime.datetime, member_id: int) -> None:
    """The active card of a deactivated member is revoked and an open visit is ended."""
    card = active_card(db, member_id)
    if card is not None:
        card.end(CARD_REVOKED, now.date())
    visit = open_visit_of_member(db, member_id)
    if visit is not None:
        visit.close(now, CLOSED_BY_STAFF)
    db.flush()


def _someone_inside(db: Session, branch_id: int) -> bool:
    return db.scalar(sa.select(Visit.id).where(Visit.branch_id == branch_id, Visit.is_open).limit(1)) is not None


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
    """The latest card, the branch the member is inside of and the visits of this month."""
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
