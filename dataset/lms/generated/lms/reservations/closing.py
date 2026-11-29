"""Ending a reservation without a loan: cancellation (LIB-RES-13, LIB-MEM-10) and expiry (LIB-RES-11)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.catalog.models import Copy
from lms.core.errors import Conflict
from lms.members.models import Member
from lms.reservations.events import emit
from lms.reservations.models import (
    ACTIVE_STATUSES,
    CANCEL_MEMBER_DEACTIVATED,
    CANCELLED,
    EXPIRED,
    READY,
    Reservation,
)
from lms.reservations.queries import held_copy, queue_order, ready_reservation_for_copy
from lms.reservations.release import release_copy


def _cancel(
    db: Session, now: datetime.datetime, actor_user_id: int | None, reservation: Reservation, reason: str
) -> Copy | None:
    """Mark the reservation cancelled; returns the held copy that must be released (if it was ``ready``)."""
    was_ready = reservation.status == READY
    reservation.status = CANCELLED
    reservation.closed_at = now
    reservation.cancel_reason = reason
    emit(db, now, "reservation_cancelled", reservation, actor_user_id, reason=reason)
    return held_copy(db, reservation) if was_ready else None


def cancel_reservation(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    reservation: Reservation,
    reason: str,
) -> Reservation:
    """LIB-RES-13."""
    if not reservation.is_active:
        raise Conflict(
            "The reservation is not active", code="RESERVATION_NOT_ACTIVE", details={"status": reservation.status}
        )
    copy = _cancel(db, now, actor.id, reservation, reason)
    if copy is not None:
        release_copy(db, copy, now, holidays, actor.id)
    return reservation


def cancel_for_deactivation(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], member: Member
) -> None:
    """LIB-MEM-10: all active reservations of the member are cancelled (``member_deactivated``)."""
    active = db.scalars(
        sa.select(Reservation)
        .where(Reservation.member_id == member.id, Reservation.status.in_(ACTIVE_STATUSES))
        .order_by(Reservation.id)
    ).all()
    held = [copy for r in active if (copy := _cancel(db, now, actor.id, r, CANCEL_MEMBER_DEACTIVATED)) is not None]
    for copy in held:  # release only after all are cancelled, so none of them is offered the copy again
        release_copy(db, copy, now, holidays, actor.id)


def is_stale(reservation: Reservation, today: datetime.date) -> bool:
    """A ``ready`` reservation whose ``hold_until`` date has passed."""
    return reservation.status == READY and reservation.hold_until is not None and today > reservation.hold_until


def expire(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    holidays: Container[datetime.date],
    reservation: Reservation,
) -> None:
    """LIB-RES-11: a ``ready`` reservation past ``hold_until`` expires and its copy is released."""
    copy = held_copy(db, reservation)
    reservation.status = EXPIRED
    reservation.closed_at = now
    emit(db, now, "reservation_expired", reservation, actor_user_id)
    if copy is not None:
        release_copy(db, copy, now, holidays, actor_user_id)


def process_expired(db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]) -> int:
    """LIB-RES-11: expire every ``ready`` reservation whose hold has passed."""
    stale = db.scalars(
        sa.select(Reservation)
        .where(Reservation.status == READY, Reservation.hold_until < now.date())
        .order_by(Reservation.book_id, *queue_order())
    ).all()
    for reservation in stale:
        expire(db, now, actor.id, holidays, reservation)
    return len(stale)


def expire_stale_hold(
    db: Session,
    now: datetime.datetime,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    """LIB-RES-11: before an ``on_hold`` copy is lent, its reservation expires if it is past ``hold_until``."""
    if copy.status != "on_hold":
        return
    reservation = ready_reservation_for_copy(db, copy)
    if reservation is not None and is_stale(reservation, now.date()):
        expire(db, now, actor_user_id, holidays, reservation)
