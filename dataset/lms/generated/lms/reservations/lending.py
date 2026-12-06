"""Reservations at lending time (LIB-LOAN-05 step 6, LIB-RES-10)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.members.models import Member
from lms.reservations.closing import expire
from lms.reservations.events import emit
from lms.reservations.models import ACTIVE_STATUSES, Reservation
from lms.reservations.queries import held_copy, is_stale
from lms.reservations.release import release_copy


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
        expire(db, now, actor_user_id, holidays, reservation)
        return
    held = held_copy(db, reservation) if reservation.status == "ready" else None
    reservation.status = "fulfilled"
    reservation.closed_at = now
    emit(db, now, "reservation_fulfilled", reservation, actor_user_id, lent_copy_id=copy.id)
    if held is not None and held.id != copy.id:
        release_copy(db, held, now, holidays, actor_user_id)
