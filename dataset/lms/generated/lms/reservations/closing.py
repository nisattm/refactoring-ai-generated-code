"""Closing a reservation: cancel (LIB-RES-13, LIB-MEM-10), expire (LIB-RES-11) and fulfil (LIB-RES-10, LIB-LOAN-05)."""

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
from lms.reservations.models import ACTIVE_STATUSES, Reservation
from lms.reservations.queries import active_of_member, held_copy, is_stale, queue_order
from lms.reservations.release import release_copy

# --- cancelling ----------------------------------------------------------------------


def _cancel(
    db: Session, now: datetime.datetime, actor_user_id: int | None, reservation: Reservation, reason: str
) -> Copy | None:
    """Mark the reservation cancelled; returns the held copy that must be released (if it was ``ready``)."""
    was_ready = reservation.status == "ready"
    reservation.status = "cancelled"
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
    cancelled = [_cancel(db, now, actor.id, r, "member_deactivated") for r in active_of_member(db, member.id)]
    for copy in cancelled:  # release only after all are cancelled, so none of them is offered the copy again
        if copy is not None:
            release_copy(db, copy, now, holidays, actor.id)


# --- expiring ------------------------------------------------------------------------


def _expire(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    holidays: Container[datetime.date],
    reservation: Reservation,
) -> None:
    """LIB-RES-11: a ``ready`` reservation past ``hold_until`` expires and its copy is released."""
    copy = held_copy(db, reservation)
    reservation.status = "expired"
    reservation.closed_at = now
    emit(db, now, "reservation_expired", reservation, actor_user_id)
    if copy is not None:
        release_copy(db, copy, now, holidays, actor_user_id)


def process_expired(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]
) -> int:
    """LIB-RES-11: expire every ``ready`` reservation whose hold has passed."""
    stale = db.scalars(
        sa.select(Reservation)
        .where(Reservation.status == "ready", Reservation.hold_until < now.date())
        .order_by(Reservation.book_id, *queue_order())
    ).all()
    for reservation in stale:
        _expire(db, now, actor.id, holidays, reservation)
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
    reservation = db.scalar(
        sa.select(Reservation).where(Reservation.copy_id == copy.id, Reservation.status == "ready")
    )
    if reservation is not None and is_stale(reservation, now.date()):
        _expire(db, now, actor_user_id, holidays, reservation)


# --- lending -------------------------------------------------------------------------


def hold_belongs_to_member(db: Session, now: datetime.datetime, copy: Copy, member: Member) -> bool:
    """LIB-LOAN-05 step 6: the ``on_hold`` copy is held by a ``ready`` reservation of the member that has not
    passed ``hold_until`` (callers expire stale holds first, LIB-RES-11)."""
    reservation = db.scalar(
        sa.select(Reservation).where(
            Reservation.copy_id == copy.id, Reservation.member_id == member.id, Reservation.status == "ready"
        )
    )
    return reservation is not None and not is_stale(reservation, now.date())


def fulfil_for_loan(
    db: Session,
    now: datetime.datetime,
    member: Member,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None = None,
) -> None:
    """LIB-RES-10: the member's active reservation for the book of ``copy`` becomes ``fulfilled``."""
    reservation = db.scalar(
        sa.select(Reservation).where(
            Reservation.member_id == member.id,
            Reservation.book_id == copy.book_id,
            Reservation.status.in_(ACTIVE_STATUSES),
        )
    )
    if reservation is None:
        return
    if is_stale(reservation, now.date()):  # a hold past its date is expired, not fulfilled
        _expire(db, now, actor_user_id, holidays, reservation)
        return
    held = held_copy(db, reservation) if reservation.status == "ready" else None
    reservation.status = "fulfilled"
    reservation.closed_at = now
    emit(db, now, "reservation_fulfilled", reservation, actor_user_id, lent_copy_id=copy.id)
    if held is not None and held.id != copy.id:
        release_copy(db, held, now, holidays, actor_user_id)
