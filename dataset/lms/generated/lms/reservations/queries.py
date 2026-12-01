"""Read-only reservation queries (module 6)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.core.errors import NotFound
from lms.reservations.models import ACTIVE_STATUSES, READY, WAITING, Reservation


def get_reservation_or_404(db: Session, reservation_id: int) -> Reservation:
    reservation = db.get(Reservation, reservation_id)
    if reservation is None:
        raise NotFound(
            f"Reservation {reservation_id} does not exist",
            details={"resource": "reservation", "id": reservation_id},
        )
    return reservation


def queue_order() -> tuple[object, object]:
    """Order of the waiting queue of a book: oldest first, ties by id."""
    return Reservation.created_at, Reservation.id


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


def active_for_member_and_book(db: Session, member_id: int, book_id: int) -> Reservation | None:
    """The active reservation of the member for the book, if any."""
    return db.scalar(
        sa.select(Reservation).where(
            Reservation.member_id == member_id,
            Reservation.book_id == book_id,
            Reservation.status.in_(ACTIVE_STATUSES),
        )
    )


def ready_hold_for_copy(db: Session, copy: Copy, member_id: int | None = None) -> Reservation | None:
    """The ``ready`` reservation holding ``copy`` (optionally: of the given member)."""
    stmt = sa.select(Reservation).where(Reservation.copy_id == copy.id, Reservation.status == READY)
    if member_id is not None:
        stmt = stmt.where(Reservation.member_id == member_id)
    return db.scalar(stmt)


def held_copy(db: Session, reservation: Reservation) -> Copy | None:
    return db.get(Copy, reservation.copy_id) if reservation.copy_id is not None else None


def queue_position(db: Session, reservation: Reservation) -> int | None:
    """``ReservationOut.queue_position``: 1 + earlier ``waiting`` reservations of the same book."""
    if reservation.status != WAITING:
        return None
    earlier = sa.or_(
        Reservation.created_at < reservation.created_at,
        sa.and_(Reservation.created_at == reservation.created_at, Reservation.id < reservation.id),
    )
    stmt = sa.select(sa.func.count()).select_from(Reservation).where(
        Reservation.book_id == reservation.book_id, Reservation.status == WAITING, earlier
    )
    return 1 + (db.scalar(stmt) or 0)


def first_waiting(db: Session, book_id: int) -> Reservation | None:
    stmt = sa.select(Reservation).where(Reservation.book_id == book_id, Reservation.status == WAITING)
    return db.scalars(stmt.order_by(*queue_order()).limit(1)).first()


def stale_ready(db: Session, today: datetime.date) -> list[Reservation]:
    """``ready`` reservations whose hold has passed, grouped by book in queue order."""
    return list(
        db.scalars(
            sa.select(Reservation)
            .where(Reservation.status == READY, Reservation.hold_until < today)
            .order_by(Reservation.book_id, *queue_order())
        ).all()
    )


def active_of_member(db: Session, member_id: int) -> list[Reservation]:
    return list(
        db.scalars(
            sa.select(Reservation)
            .where(Reservation.member_id == member_id, Reservation.status.in_(ACTIVE_STATUSES))
            .order_by(Reservation.id)
        ).all()
    )
