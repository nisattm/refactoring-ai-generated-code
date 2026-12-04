"""Reservations for the people behind a suggestion and the arrival of ordered copies."""

from __future__ import annotations

import datetime
from collections.abc import Collection, Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.errors import Conflict
from lms.notifications.service import notify_suggestion
from lms.reservations.service import create_reservation
from lms.suggestions import rules
from lms.suggestions.common import record_event
from lms.suggestions.models import Suggestion, Support
from lms.suggestions.views import supporters_of


def _people(suggestion: Suggestion, supporters: list[Support], *, only_reserving: bool) -> list[int]:
    ids = [suggestion.member_id]
    ids += [s.member_id for s in supporters if s.reserve_on_arrival or not only_reserving]
    return list(dict.fromkeys(ids))


def people_of(db: Session, suggestion: Suggestion, *, only_reserving: bool) -> list[int]:
    """The member of the suggestion, then its supporters in support order. With ``only_reserving``, only the
    supporters who want a reservation on arrival."""
    return _people(suggestion, supporters_of(db, suggestion.id), only_reserving=only_reserving)


def _reserve(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    suggestion: Suggestion,
    people: list[int],
    book_id: int,
    ignore_copy_ids: Collection[int],
) -> None:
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
            # A person for whom the reservation rules fail must not stop the others from getting their
            # reservations, so that person is skipped. Only rule violations (``Conflict``) are skipped.
            continue


def create_reservations(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    suggestion: Suggestion,
    book_id: int,
    ignore_copy_ids: Collection[int] = (),
) -> None:
    """The member, then each supporter with ``reserve_on_arrival`` (in support order), reserve the book for pickup
    at the branch of the suggestion. A person for whom the reservation rules fail is skipped."""
    people = people_of(db, suggestion, only_reserving=True)
    _reserve(db, now, actor, holidays, suggestion, people, book_id, ignore_copy_ids)


def _mark_available(
    db: Session, now: datetime.datetime, actor: User, suggestion: Suggestion, order_id: int, book_id: int
) -> None:
    suggestion.status = rules.AVAILABLE
    suggestion.available_at = now
    record_event(
        db,
        now,
        actor.id,
        "suggestion_available",
        suggestion.id,
        {"purchase_order_id": order_id, "book_id": book_id},
    )


def _notify_available(db: Session, now: datetime.datetime, suggestion: Suggestion, people: list[int]) -> None:
    for member_id in people:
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
    """The ``ordered`` suggestions of the order for the book become ``available``, their people get reservations
    and are notified. The new copies are released by the caller afterwards."""
    stmt = sa.select(Suggestion).where(
        Suggestion.purchase_order_id == order_id,
        Suggestion.book_id == book_id,
        Suggestion.status == rules.ORDERED,
    )
    for suggestion in db.scalars(stmt.order_by(Suggestion.id)).all():
        supporters = supporters_of(db, suggestion.id)
        _mark_available(db, now, actor, suggestion, order_id, book_id)
        reserving = _people(suggestion, supporters, only_reserving=True)
        _reserve(db, now, actor, holidays, suggestion, reserving, book_id, new_copy_ids)
        _notify_available(db, now, suggestion, _people(suggestion, supporters, only_reserving=False))
