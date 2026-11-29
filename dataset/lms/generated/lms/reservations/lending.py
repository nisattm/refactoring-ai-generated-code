"""Interaction of reservations with lending (LIB-LOAN-05 step 6, LIB-RES-10)."""

from __future__ import annotations

import datetime
from collections.abc import Container

from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.members.models import Member
from lms.reservations.closing import expire, is_stale
from lms.reservations.events import emit
from lms.reservations.models import FULFILLED, READY
from lms.reservations.queries import active_reservation_for_book, held_copy, ready_reservation_for_copy
from lms.reservations.release import release_copy


def hold_belongs_to_member(db: Session, now: datetime.datetime, copy: Copy, member: Member) -> bool:
    """LIB-LOAN-05 step 6: the ``on_hold`` copy is held by a ``ready`` reservation of the member that has not
    passed ``hold_until`` (callers expire stale holds first, LIB-RES-11)."""
    reservation = ready_reservation_for_copy(db, copy, member)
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
    reservation = active_reservation_for_book(db, member, copy.book_id)
    if reservation is None:
        return
    if is_stale(reservation, now.date()):  # a hold past its date is expired, not fulfilled
        expire(db, now, actor_user_id, holidays, reservation)
        return
    held = held_copy(db, reservation) if reservation.status == READY else None
    reservation.status = FULFILLED
    reservation.closed_at = now
    emit(db, now, "reservation_fulfilled", reservation, actor_user_id, lent_copy_id=copy.id)
    if held is not None and held.id != copy.id:
        release_copy(db, held, now, holidays, actor_user_id)
