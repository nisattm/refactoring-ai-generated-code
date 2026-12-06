"""Read-only reservation queries and predicates."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.core.errors import NotFound
from lms.reservations.models import ACTIVE_STATUSES, Reservation


def get_reservation_or_404(db: Session, reservation_id: int) -> Reservation:
    reservation = db.get(Reservation, reservation_id)
    if reservation is None:
        raise NotFound(
            f"Reservation {reservation_id} does not exist",
            details={"resource": "reservation", "id": reservation_id},
        )
    return reservation


def count_active(db: Session, member_id: int) -> int:
    """Active reservations (``waiting``, ``in_transit``, ``ready``) of a member."""
    stmt = sa.select(sa.func.count()).select_from(Reservation).where(
        Reservation.member_id == member_id, Reservation.status.in_(ACTIVE_STATUSES)
    )
    return db.scalar(stmt) or 0


def book_has_active_reservation(db: Session, book_id: int) -> bool:
    """LIB-LOAN-07: any member has an active reservation for the book."""
    stmt = sa.select(Reservation.id).where(Reservation.book_id == book_id, Reservation.status.in_(ACTIVE_STATUSES))
    return db.scalar(stmt.limit(1)) is not None


def queue_order() -> tuple[Any, Any]:
    """Queue order of reservations of one book: oldest first, ties by id."""
    return Reservation.created_at, Reservation.id


def queue_position(db: Session, reservation: Reservation) -> int | None:
    """``ReservationOut.queue_position``: 1 + earlier ``waiting`` reservations of the same book."""
    if reservation.status != "waiting":
        return None
    earlier = sa.or_(
        Reservation.created_at < reservation.created_at,
        sa.and_(Reservation.created_at == reservation.created_at, Reservation.id < reservation.id),
    )
    stmt = sa.select(sa.func.count()).select_from(Reservation).where(
        Reservation.book_id == reservation.book_id, Reservation.status == "waiting", earlier
    )
    return 1 + (db.scalar(stmt) or 0)


def first_waiting(db: Session, book_id: int) -> Reservation | None:
    """The ``waiting`` reservation of the book that is first in the queue."""
    stmt = sa.select(Reservation).where(Reservation.book_id == book_id, Reservation.status == "waiting")
    return db.scalars(stmt.order_by(*queue_order()).limit(1)).first()


def held_copy(db: Session, reservation: Reservation) -> Copy | None:
    """The copy assigned to the reservation, if any."""
    return db.get(Copy, reservation.copy_id) if reservation.copy_id is not None else None


def is_stale(reservation: Reservation, today: datetime.date) -> bool:
    """A ``ready`` reservation whose ``hold_until`` date has passed."""
    return reservation.status == "ready" and reservation.hold_until is not None and today > reservation.hold_until
