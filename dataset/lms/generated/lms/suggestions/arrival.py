"""Reservations for the people behind a suggestion and the arrival of ordered copies (LIB-SUG-18, LIB-SUG-30 to
LIB-SUG-33)."""

from __future__ import annotations

import datetime
from collections.abc import Collection, Container, Sequence

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.errors import Conflict
from lms.notifications.service import notify_suggestion
from lms.reservations.service import create_reservation
from lms.suggestions.common import audit_suggestion
from lms.suggestions.models import AVAILABLE, ORDERED, Suggestion, Support
from lms.suggestions.service import supporters_of


def create_reservations(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    suggestion: Suggestion,
    book_id: int,
    ignore_copy_ids: Collection[int] = (),
    supporters: Sequence[Support] | None = None,
) -> None:
    """LIB-SUG-33: the member, then each supporter with ``reserve_on_arrival`` (in support order), reserve the book
    for pickup at the branch of the suggestion. A person for whom LIB-RES-02 fails is skipped. ``supporters`` are
    the supports of the suggestion; ``None`` loads them."""
    if supporters is None:
        supporters = supporters_of(db, suggestion.id)
    people = [suggestion.member_id]
    people += [s.member_id for s in supporters if s.reserve_on_arrival]
    for member_id in people:
        try:
            create_reservation(
                db,
                now,
                actor,
                holidays,
                member_id=member_id,
                book_id=book_id,
                pickup_branch_id=suggestion.branch_id,
                ignore_copy_ids=ignore_copy_ids,
            )
        except Conflict:
            continue


def _audience(suggestion: Suggestion, supporters: Sequence[Support]) -> list[int]:
    """The member and the supporters of a suggestion, each once, in that order."""
    people = [suggestion.member_id] + [s.member_id for s in supporters]
    return list(dict.fromkeys(people))


def _notify_available(db: Session, now: datetime.datetime, suggestion: Suggestion, audience: list[int]) -> None:
    for member_id in audience:
        notify_suggestion(
            db,
            now,
            member_id,
            "suggestion_available",
            f'"{suggestion.title}" you suggested or supported is now available at the library.',
            suggestion_id=suggestion.id,
        )


def make_available(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    order_id: int,
    book_id: int,
    new_copy_ids: Collection[int],
) -> None:
    """LIB-SUG-30: the ``ordered`` suggestions of the order for the book become ``available``, their people get
    reservations and are notified. The new copies are released by the caller afterwards."""
    stmt = sa.select(Suggestion).where(
        Suggestion.purchase_order_id == order_id, Suggestion.book_id == book_id, Suggestion.status == ORDERED
    )
    for suggestion in db.scalars(stmt.order_by(Suggestion.id)).all():
        suggestion.status = AVAILABLE
        suggestion.available_at = now
        audit_suggestion(
            db,
            now,
            actor.id,
            "suggestion_available",
            suggestion.id,
            {"purchase_order_id": order_id, "book_id": book_id},
        )
        supporters = supporters_of(db, suggestion.id)
        create_reservations(db, now, actor, holidays, suggestion, book_id, new_copy_ids, supporters)
        _notify_available(db, now, suggestion, _audience(suggestion, supporters))
