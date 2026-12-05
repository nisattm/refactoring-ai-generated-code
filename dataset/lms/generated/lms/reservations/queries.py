"""Lookups of reservations, used inside module 6 and by other modules."""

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


def member_has_active_reservation(db: Session, member_id: int, book_id: int) -> bool:
    stmt = sa.select(Reservation.id).where(
        Reservation.member_id == member_id, Reservation.book_id == book_id, Reservation.status.in_(ACTIVE_STATUSES)
    )
    return db.scalar(stmt.limit(1)) is not None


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


def queue_order() -> tuple[Any, Any]:
    return Reservation.created_at, Reservation.id


def first_waiting(db: Session, book_id: int) -> Reservation | None:
    stmt = sa.select(Reservation).where(Reservation.book_id == book_id, Reservation.status == "waiting")
    return db.scalars(stmt.order_by(*queue_order()).limit(1)).first()


def active_of_member(db: Session, member_id: int) -> list[Reservation]:
    """The active reservations of a member, ordered by id."""
    return list(
        db.scalars(
            sa.select(Reservation)
            .where(Reservation.member_id == member_id, Reservation.status.in_(ACTIVE_STATUSES))
            .order_by(Reservation.id)
        ).all()
    )


def held_copy(db: Session, reservation: Reservation) -> Copy | None:
    return db.get(Copy, reservation.copy_id) if reservation.copy_id is not None else None


def is_stale(reservation: Reservation, today: datetime.date) -> bool:
    """A ``ready`` reservation whose ``hold_until`` has passed."""
    return reservation.status == "ready" and reservation.hold_until is not None and today > reservation.hold_until
