"""Business logic of module 6: reservations (LIB-RES-01 to LIB-RES-14).

Also holds the release procedure (LIB-RES-08) that other modules call when a copy becomes free.
Read-only queries live in ``queries``, the creation rules in ``rules``; the names other modules use are
re-exported here.
"""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.branches.service import start_transfer
from lms.catalog.models import Book, Copy
from lms.catalog.status import set_status
from lms.core.calendar import add_working_days
from lms.core.errors import Conflict, reference_not_found
from lms.members.models import Member
from lms.notifications.service import notify_reservation
from lms.reservations import queries
from lms.reservations.models import CANCELLED, EXPIRED, FULFILLED, IN_TRANSIT, READY, WAITING, Reservation
from lms.reservations.queries import (
    book_has_active_reservation,
    count_active,
    get_reservation_or_404,
    queue_position,
)
from lms.reservations.rules import RESERVATION_LIMIT, check_can_reserve

__all__ = [
    "HOLD_WORKING_DAYS",
    "RESERVATION_LIMIT",
    "book_has_active_reservation",
    "cancel_for_deactivation",
    "cancel_reservation",
    "count_active",
    "create_reservation",
    "expire_stale_hold",
    "fulfil_for_loan",
    "get_reservation_or_404",
    "hold_belongs_to_member",
    "make_ready",
    "process_expired",
    "queue_position",
    "release_copy",
]

HOLD_WORKING_DAYS = 3

MEMBER_REQUEST = "member_request"

_NOTIFIED_EVENTS = frozenset({"reservation_ready", "reservation_in_transit", "reservation_expired"})


def _emit(
    db: Session,
    now: datetime.datetime,
    event: str,
    reservation: Reservation,
    actor_user_id: int | None,
    **extra: Any,
) -> None:
    """Report a reservation event (section 13) to the audit log and, where LIB-NOT-01 says so, notify the member."""
    details: dict[str, Any] = {
        "book_id": reservation.book_id,
        "member_id": reservation.member_id,
        "pickup_branch_id": reservation.pickup_branch_id,
        "copy_id": reservation.copy_id,
    }
    details.update(extra)
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="reservation",
        entity_id=reservation.id,
        details=details,
    )
    if event in _NOTIFIED_EVENTS or (event == "reservation_cancelled" and extra.get("reason") != MEMBER_REQUEST):
        notify_reservation(db, now, event, reservation)


# --- release procedure -------------------------------------------------------------


def make_ready(
    db: Session,
    now: datetime.datetime,
    reservation: Reservation,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    """LIB-RES-09: the copy is held at its current branch for the reservation."""
    today = now.date()
    reservation.status = READY
    reservation.copy_id = copy.id
    reservation.ready_on = today
    reservation.hold_until = add_working_days(today, HOLD_WORKING_DAYS, holidays)
    set_status(copy, "on_hold")
    _emit(
        db,
        now,
        "reservation_ready",
        reservation,
        actor_user_id,
        ready_on=today.isoformat(),
        hold_until=reservation.hold_until.isoformat(),
    )


def _send_to_pickup_branch(
    db: Session,
    now: datetime.datetime,
    reservation: Reservation,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    reservation.status = IN_TRANSIT
    reservation.copy_id = copy.id
    start_transfer(db, now, actor_user_id, copy, reservation.pickup_branch_id, "reservation", holidays, reservation.id)
    _emit(db, now, "reservation_in_transit", reservation, actor_user_id)


def _return_to_shelf(
    db: Session,
    now: datetime.datetime,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    """Nobody is waiting: the copy becomes available, or goes back to its home branch."""
    if copy.current_branch_id != copy.home_branch_id:
        start_transfer(db, now, actor_user_id, copy, copy.home_branch_id, "return_home", holidays)
    elif copy.status != "available":
        set_status(copy, "available")


def release_copy(
    db: Session,
    copy: Copy,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor_user_id: int | None = None,
) -> None:
    """LIB-RES-08: a copy became free; the first waiting reservation of its book takes it."""
    reservation = queries.first_waiting(db, copy.book_id)
    if reservation is None:
        _return_to_shelf(db, now, copy, holidays, actor_user_id)
    elif reservation.pickup_branch_id == copy.current_branch_id:
        make_ready(db, now, reservation, copy, holidays, actor_user_id)
    else:
        _send_to_pickup_branch(db, now, reservation, copy, holidays, actor_user_id)


# --- creation ------------------------------------------------------------------------


def create_reservation(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    *,
    member_id: int,
    book_id: int,
    pickup_branch_id: int,
) -> Reservation:
    """LIB-RES-01, LIB-RES-02, LIB-RES-05."""
    branch = db.get(Branch, pickup_branch_id)
    if branch is None:
        raise reference_not_found("pickup_branch_id", pickup_branch_id)
    if db.get(Book, book_id) is None:
        raise reference_not_found("book_id", book_id)
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)

    check_can_reserve(db, now.date(), member, book_id, branch)

    reservation = Reservation(
        book_id=book_id, member_id=member_id, pickup_branch_id=pickup_branch_id, status=WAITING, created_at=now
    )
    db.add(reservation)
    db.flush()
    _emit(db, now, "reservation_created", reservation, actor.id)

    _assign_available_copies(db, now, book_id, holidays, actor.id)
    return reservation


def _assign_available_copies(
    db: Session,
    now: datetime.datetime,
    book_id: int,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    """LIB-RES-05: a copy that is available at another branch is assigned at once."""
    available = db.scalars(
        sa.select(Copy).where(Copy.book_id == book_id, Copy.status == "available").order_by(Copy.id)
    ).all()
    for copy in available:
        if queries.first_waiting(db, book_id) is None:
            break
        release_copy(db, copy, now, holidays, actor_user_id)


# --- closing -------------------------------------------------------------------------


def _cancel(
    db: Session, now: datetime.datetime, actor_user_id: int | None, reservation: Reservation, reason: str
) -> Copy | None:
    """Mark the reservation cancelled; returns the held copy that must be released (if it was ``ready``)."""
    was_ready = reservation.status == READY
    reservation.status = CANCELLED
    reservation.closed_at = now
    reservation.cancel_reason = reason
    _emit(db, now, "reservation_cancelled", reservation, actor_user_id, reason=reason)
    return queries.held_copy(db, reservation) if was_ready else None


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
    held = [
        copy
        for reservation in queries.active_of_member(db, member.id)
        if (copy := _cancel(db, now, actor.id, reservation, "member_deactivated")) is not None
    ]
    for copy in held:  # release only after all are cancelled, so none of them is offered the copy again
        release_copy(db, copy, now, holidays, actor.id)


def _expire(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    holidays: Container[datetime.date],
    reservation: Reservation,
) -> None:
    """LIB-RES-11: a ``ready`` reservation past ``hold_until`` expires and its copy is released."""
    copy = queries.held_copy(db, reservation)
    reservation.status = EXPIRED
    reservation.closed_at = now
    _emit(db, now, "reservation_expired", reservation, actor_user_id)
    if copy is not None:
        release_copy(db, copy, now, holidays, actor_user_id)


def process_expired(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]
) -> int:
    """LIB-RES-11: expire every ``ready`` reservation whose hold has passed."""
    stale = queries.stale_ready(db, now.date())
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
    reservation = queries.ready_hold_for_copy(db, copy)
    if reservation is not None and reservation.is_stale(now.date()):
        _expire(db, now, actor_user_id, holidays, reservation)


# --- lending -------------------------------------------------------------------------


def hold_belongs_to_member(db: Session, now: datetime.datetime, copy: Copy, member: Member) -> bool:
    """LIB-LOAN-05 step 6: the ``on_hold`` copy is held by a ``ready`` reservation of the member that has not
    passed ``hold_until`` (callers expire stale holds first, LIB-RES-11)."""
    reservation = queries.ready_hold_for_copy(db, copy, member.id)
    return reservation is not None and not reservation.is_stale(now.date())


def fulfil_for_loan(
    db: Session,
    now: datetime.datetime,
    member: Member,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None = None,
) -> None:
    """LIB-RES-10: the member's active reservation for the book of ``copy`` becomes ``fulfilled``."""
    reservation = queries.active_for_member_and_book(db, member.id, copy.book_id)
    if reservation is None:
        return
    if reservation.is_stale(now.date()):  # a hold past its date is expired, not fulfilled
        _expire(db, now, actor_user_id, holidays, reservation)
        return
    held = queries.held_copy(db, reservation) if reservation.status == READY else None
    reservation.status = FULFILLED
    reservation.closed_at = now
    _emit(db, now, "reservation_fulfilled", reservation, actor_user_id, lent_copy_id=copy.id)
    if held is not None and held.id != copy.id:
        release_copy(db, held, now, holidays, actor_user_id)
