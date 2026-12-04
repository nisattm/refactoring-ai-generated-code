"""Business logic of module 6: reservations (LIB-RES-01 to LIB-RES-14).

Also holds the release procedure (LIB-RES-08) that other modules call when a copy becomes free. Lookups live in
``queries``, audit and notification side effects in ``events``; the names other modules use are re-exported here.
"""

from __future__ import annotations

import datetime
from collections.abc import Collection, Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.branches.service import start_transfer
from lms.catalog.models import Book, Copy
from lms.catalog.status import GONE_STATUSES, set_status
from lms.core.calendar import add_working_days
from lms.core.errors import Conflict, reference_not_found
from lms.courses.placement import place_on_release
from lms.loans.models import Loan
from lms.members.models import Member
from lms.reservations.events import emit
from lms.reservations.models import (
    CANCELLED,
    EXPIRED,
    FULFILLED,
    IN_TRANSIT,
    READY,
    WAITING,
    Reservation,
)
from lms.reservations.queries import (
    QUEUE_ORDER,
    active_for_member,
    active_for_member_and_book,
    book_has_active_reservation,
    count_active,
    first_waiting,
    get_reservation_or_404,
    held_copy,
    is_stale,
    queue_position,
    ready_for_copy,
)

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

RESERVATION_LIMIT = 3
HOLD_WORKING_DAYS = 3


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
    emit(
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
    """The copy is at another branch than the pickup branch: it travels there for the reservation."""
    reservation.status = IN_TRANSIT
    reservation.copy_id = copy.id
    start_transfer(db, now, actor_user_id, copy, reservation.pickup_branch_id, "reservation", holidays, reservation.id)
    emit(db, now, "reservation_in_transit", reservation, actor_user_id)


def _return_to_shelf(
    db: Session,
    now: datetime.datetime,
    copy: Copy,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    """No reservation wants the copy: it becomes available, or travels back to its home branch."""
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
    *,
    course_reserves: bool = True,
) -> None:
    """LIB-RES-08: a copy became free; the first waiting reservation of its book takes it. Course reserves come
    first (LIB-CRS-22), except for a copy that LIB-CRS-06, LIB-CRS-16 or LIB-CRS-21 take off reserve."""
    if course_reserves and place_on_release(db, copy, now, actor_user_id):
        return
    # LIB-PRE-07: a fragile copy is not given to a reservation.
    reservation = None if copy.condition == "fragile" else first_waiting(db, copy.book_id)
    if reservation is None:
        _return_to_shelf(db, now, copy, holidays, actor_user_id)
    elif reservation.pickup_branch_id == copy.current_branch_id:
        make_ready(db, now, reservation, copy, holidays, actor_user_id)
    else:
        _send_to_pickup_branch(db, now, reservation, copy, holidays, actor_user_id)


# --- creation ------------------------------------------------------------------------


def _check_can_reserve(
    db: Session,
    today: datetime.date,
    branch: Branch,
    member: Member,
    book_id: int,
    ignore_copy_ids: Collection[int],
) -> None:
    """LIB-RES-02: the 409 checks of a new reservation, in the order of the specification."""
    if not branch.is_active:  # LIB-BR-04: before all other 409 checks
        raise Conflict(
            f"Branch {branch.code} is inactive",
            code="BRANCH_INACTIVE",
            details={"field": "pickup_branch_id", "id": branch.id},
        )
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")
    lendable = sa.select(Copy.id).where(Copy.book_id == book_id, Copy.status.not_in(GONE_STATUSES)).limit(1)
    if db.scalar(lendable) is None:
        raise Conflict("The book has no copy that can be lent", code="BOOK_NOT_LENDABLE", details={"book_id": book_id})
    if active_for_member_and_book(db, member.id, book_id) is not None:
        raise Conflict(
            "The member already has an active reservation for this book",
            code="DUPLICATE_RESERVATION",
            details={"book_id": book_id},
        )
    borrowed = (
        sa.select(Loan.id)
        .join(Copy, Copy.id == Loan.copy_id)
        .where(Loan.member_id == member.id, Loan.status == "open", Copy.book_id == book_id)
    )
    if db.scalar(borrowed.limit(1)) is not None:
        raise Conflict(
            "The member has already borrowed a copy of this book",
            code="ALREADY_BORROWED",
            details={"book_id": book_id},
        )
    if count_active(db, member.id) >= RESERVATION_LIMIT:
        raise Conflict(
            "The member has reached the reservation limit",
            code="RESERVATION_LIMIT_REACHED",
            details={"limit": RESERVATION_LIMIT},
        )
    at_pickup = sa.select(Copy.id).where(
        Copy.book_id == book_id,
        Copy.status == "available",
        Copy.condition != "fragile",  # LIB-PRE-30
        Copy.current_branch_id == branch.id,
        Copy.id.not_in(ignore_copy_ids),
    )
    if db.scalar(at_pickup.limit(1)) is not None:
        raise Conflict(
            "A copy is available at the pickup branch",
            code="COPY_AVAILABLE_AT_BRANCH",
            details={"pickup_branch_id": branch.id},
        )


def _assign_available_copies(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    holidays: Container[datetime.date],
    book_id: int,
    ignore_copy_ids: Collection[int],
) -> None:
    """LIB-RES-05: copies that are available (at other branches) go to the waiting reservations at once."""
    available = db.scalars(
        sa.select(Copy)
        .where(
            Copy.book_id == book_id,
            Copy.status == "available",
            Copy.condition != "fragile",  # LIB-PRE-07
            Copy.id.not_in(ignore_copy_ids),
        )
        .order_by(Copy.id)
    ).all()
    for copy in available:
        if first_waiting(db, book_id) is None:
            break
        release_copy(db, copy, now, holidays, actor_user_id)


def create_reservation(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    *,
    member_id: int,
    book_id: int,
    pickup_branch_id: int,
    ignore_copy_ids: Collection[int] = (),
) -> Reservation:
    """LIB-RES-01, LIB-RES-02, LIB-RES-05. ``ignore_copy_ids``: copies that are not yet released (LIB-SUG-33); they
    do not count for check 7 and are not assigned at once."""
    branch = db.get(Branch, pickup_branch_id)
    if branch is None:
        raise reference_not_found("pickup_branch_id", pickup_branch_id)
    if db.get(Book, book_id) is None:
        raise reference_not_found("book_id", book_id)
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)

    _check_can_reserve(db, now.date(), branch, member, book_id, ignore_copy_ids)

    reservation = Reservation(
        book_id=book_id, member_id=member_id, pickup_branch_id=pickup_branch_id, status=WAITING, created_at=now
    )
    db.add(reservation)
    db.flush()
    emit(db, now, "reservation_created", reservation, actor.id)
    _assign_available_copies(db, now, actor.id, holidays, book_id, ignore_copy_ids)
    return reservation


# --- closing -------------------------------------------------------------------------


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
    cancelled = [_cancel(db, now, actor.id, r, "member_deactivated") for r in active_for_member(db, member.id)]
    for copy in cancelled:  # release only after all are cancelled, so none of them is offered the copy again
        if copy is not None:
            release_copy(db, copy, now, holidays, actor.id)


def _expire(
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
        .order_by(Reservation.book_id, *QUEUE_ORDER)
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
    reservation = ready_for_copy(db, copy)
    if reservation is not None and is_stale(reservation, now.date()):
        _expire(db, now, actor_user_id, holidays, reservation)


# --- lending -------------------------------------------------------------------------


def hold_belongs_to_member(db: Session, now: datetime.datetime, copy: Copy, member: Member) -> bool:
    """LIB-LOAN-05 step 6: the ``on_hold`` copy is held by a ``ready`` reservation of the member that has not
    passed ``hold_until`` (callers expire stale holds first, LIB-RES-11)."""
    reservation = ready_for_copy(db, copy, member.id)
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
    reservation = active_for_member_and_book(db, member.id, copy.book_id)
    if reservation is None:
        return
    if is_stale(reservation, now.date()):  # a hold past its date is expired, not fulfilled
        _expire(db, now, actor_user_id, holidays, reservation)
        return
    held = held_copy(db, reservation) if reservation.status == READY else None
    reservation.status = FULFILLED
    reservation.closed_at = now
    emit(db, now, "reservation_fulfilled", reservation, actor_user_id, lent_copy_id=copy.id)
    if held is not None and held.id != copy.id:
        release_copy(db, held, now, holidays, actor_user_id)
