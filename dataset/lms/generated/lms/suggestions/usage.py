"""Light-weight lookups and hooks of module 25 used by other modules (members, branches, catalog, purchasing).

Imports only models, rules, schemas, the audit log and ``common``, so that the other modules can use it without
import cycles."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.suggestions import rules
from lms.suggestions.common import audit_suggestion
from lms.suggestions.models import (
    APPROVED,
    APPROVED_OR_LATER,
    COUNTED_FOR_BOOK,
    OPEN_STATUSES,
    ORDERED,
    SUBMITTED,
    WITHDRAWN,
    Suggestion,
    Support,
)
from lms.suggestions.schemas import SuggestionSummaryOut

# --- effects on other modules ---------------------------------------------------------------


def branch_has_open(db: Session, branch_id: int) -> bool:
    """LIB-SUG-47."""
    stmt = sa.select(Suggestion.id).where(Suggestion.branch_id == branch_id, Suggestion.status.in_(OPEN_STATUSES))
    return db.scalar(stmt.limit(1)) is not None


def book_in_use(db: Session, book_id: int) -> bool:
    """LIB-SUG-39: the book of an ``approved``, ``ordered`` or ``available`` suggestion cannot be deleted."""
    stmt = sa.select(Suggestion.id).where(Suggestion.book_id == book_id, Suggestion.status.in_(APPROVED_OR_LATER))
    return db.scalar(stmt.limit(1)) is not None


def book_open_count(db: Session, book_id: int) -> int:
    """LIB-SUG-41: ``BookOut.open_suggestions``."""
    stmt = (
        sa.select(sa.func.count())
        .select_from(Suggestion)
        .where(Suggestion.book_id == book_id, Suggestion.status.in_(COUNTED_FOR_BOOK))
    )
    return db.scalar(stmt) or 0


def order_suggestion_ids(db: Session, order_id: int) -> list[int]:
    """LIB-SUG-40: ``suggestion_ids`` of a purchase order, ascending."""
    return list(
        db.scalars(sa.select(Suggestion.id).where(Suggestion.purchase_order_id == order_id).order_by(Suggestion.id))
    )


def has_ordered(db: Session, order_id: int, book_id: int) -> bool:
    """LIB-SUG-30: the order has an ``ordered`` suggestion for the book."""
    stmt = sa.select(Suggestion.id).where(
        Suggestion.purchase_order_id == order_id, Suggestion.book_id == book_id, Suggestion.status == ORDERED
    )
    return db.scalar(stmt.limit(1)) is not None


def _back_to_approved(suggestion: Suggestion) -> None:
    suggestion.status = APPROVED
    suggestion.purchase_order_id = None
    suggestion.ordered_at = None


def _ordered_of_order(db: Session, order_id: int) -> list[Suggestion]:
    """The ``ordered`` suggestions of a purchase order, ascending."""
    stmt = sa.select(Suggestion).where(Suggestion.purchase_order_id == order_id, Suggestion.status == ORDERED)
    return list(db.scalars(stmt.order_by(Suggestion.id)))


def on_order_lines_replaced(db: Session, order_id: int, book_ids: set[int]) -> None:
    """LIB-SUG-29: suggestions of the draft order whose book is no longer in its lines go back to ``approved``."""
    for suggestion in _ordered_of_order(db, order_id):
        if suggestion.book_id not in book_ids:
            _back_to_approved(suggestion)


def on_order_cancelled(db: Session, order_id: int) -> None:
    """LIB-SUG-29: the ``ordered`` suggestions of a cancelled order go back to ``approved``."""
    for suggestion in _ordered_of_order(db, order_id):
        _back_to_approved(suggestion)


def on_member_deactivated(db: Session, now: datetime.datetime, actor_user_id: int | None, member_id: int) -> None:
    """LIB-SUG-36: ``submitted`` suggestions of the member are withdrawn and their supports of open suggestions
    removed; ``approved`` and ``ordered`` suggestions stay. Nobody is notified."""
    submitted = db.scalars(
        sa.select(Suggestion)
        .where(Suggestion.member_id == member_id, Suggestion.status == SUBMITTED)
        .order_by(Suggestion.id)
    )
    for suggestion in submitted:
        suggestion.status = WITHDRAWN
        suggestion.withdraw_reason = "member_deactivated"
        audit_suggestion(
            db,
            now,
            actor_user_id,
            "suggestion_withdrawn",
            suggestion.id,
            {"member_id": member_id, "withdraw_reason": "member_deactivated"},
        )
    supports = db.execute(
        sa.select(Support, Suggestion.id)
        .join(Suggestion, Suggestion.id == Support.suggestion_id)
        .where(Support.member_id == member_id, Suggestion.status.in_(OPEN_STATUSES))
        .order_by(Support.id)
    ).all()
    for support, suggestion_id in supports:
        db.delete(support)
        audit_suggestion(
            db,
            now,
            actor_user_id,
            "suggestion_support_removed",
            suggestion_id,
            {"member_id": member_id, "reason": "member_deactivated"},
        )
    db.flush()


def open_count(db: Session, member_id: int) -> int:
    """Open suggestions of the member (own)."""
    stmt = (
        sa.select(sa.func.count())
        .select_from(Suggestion)
        .where(Suggestion.member_id == member_id, Suggestion.status.in_(OPEN_STATUSES))
    )
    return db.scalar(stmt) or 0


def supported_count(db: Session, member_id: int) -> int:
    """Open suggestions the member supports."""
    stmt = (
        sa.select(sa.func.count())
        .select_from(Support)
        .join(Suggestion, Suggestion.id == Support.suggestion_id)
        .where(Support.member_id == member_id, Suggestion.status.in_(OPEN_STATUSES))
    )
    return db.scalar(stmt) or 0


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> SuggestionSummaryOut:
    """LIB-SUG-38."""
    start, end = rules.year_bounds(now.year)
    available = db.scalar(
        sa.select(sa.func.count())
        .select_from(Suggestion)
        .where(Suggestion.member_id == member_id, Suggestion.available_at >= start, Suggestion.available_at < end)
    )
    return SuggestionSummaryOut(
        open=open_count(db, member_id), supported=supported_count(db, member_id), available_this_year=available or 0
    )
