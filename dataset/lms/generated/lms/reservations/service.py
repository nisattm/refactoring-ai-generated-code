"""Business logic of module 6: reservations (LIB-RES-01 to LIB-RES-14).

Also holds the release procedure (LIB-RES-08) that other modules call when a copy becomes free.
"""

from __future__ import annotations

import datetime
from collections.abc import Collection, Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.branches.service import start_transfer
from lms.catalog.models import Book, Copy
from lms.catalog.status import GONE_STATUSES, set_status
from lms.core.calendar import add_working_days
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.courses.placement import place_on_release
from lms.loans.models import Loan
from lms.members.models import Member
from lms.notifications.service import notify_reservation
from lms.reservations.models import (
    ACTIVE_STATUSES,
    STATUS_CANCELLED,
    STATUS_EXPIRED,
    STATUS_FULFILLED,
    STATUS_IN_TRANSIT,
    STATUS_READY,
    STATUS_WAITING,
    Reservation,
)

RESERVATION_LIMIT = 3
HOLD_WORKING_DAYS = 3


def get_reservation_or_404(db: Session, reservation_id: int) -> Reservation:
    reservation = db.get(Reservation, reservation_id)
    if reservation is None:
        raise NotFound(
            f"Reservation {reservation_id} does not exist",
            details={"resource": "reservation", "id": reservation_id},
        )
    return reservation


_NOTIFIED_EVENTS = frozenset({"reservation_ready", "reservation_in_transit", "reservation_expired"})


def _notifies_member(event: str, extra: dict[str, Any]) -> bool:
    """LIB-NOT-01: whether the event is also reported to the member. A cancellation is, unless the member asked
    for it themselves."""
    if event in _NOTIFIED_EVENTS:
        return True
    return event == "reservation_cancelled" and extra.get("reason") != "member_request"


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
    if _notifies_member(event, extra):
        notify_reservation(db, now, event, reservation)


# --- queries used by other modules ----------------------------------------------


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


def queue_position(db: Session, reservation: Reservation) -> int | None:
    """``ReservationOut.queue_position``: 1 + earlier ``waiting`` reservations of the same book."""
    if reservation.status != STATUS_WAITING:
        return None
    earlier = sa.or_(
        Reservation.created_at < reservation.created_at,
        sa.and_(Reservation.created_at == reservation.created_at, Reservation.id < reservation.id),
    )
    stmt = sa.select(sa.func.count()).select_from(Reservation).where(
        Reservation.book_id == reservation.book_id, Reservation.status == STATUS_WAITING, earlier
    )
    return 1 + (db.scalar(stmt) or 0)


_QUEUE_ORDER = (Reservation.created_at, Reservation.id)


def _first_waiting(db: Session, book_id: int) -> Reservation | None:
    stmt = sa.select(Reservation).where(Reservation.book_id == book_id, Reservation.status == STATUS_WAITING)
    return db.scalars(stmt.order_by(*_QUEUE_ORDER).limit(1)).first()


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
    reservation.status = STATUS_READY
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
    reservation = None if copy.condition == "fragile" else _first_waiting(db, copy.book_id)
    if reservation is None:
        _return_or_free(db, copy, now, holidays, actor_user_id)
        return
    _make_ready_or_route(db, copy, reservation, now, holidays, actor_user_id)


def _return_or_free(
    db: Session,
    copy: Copy,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    """No reservation wants the copy: it goes back to its home branch, or becomes available if it is there."""
    if copy.current_branch_id != copy.home_branch_id:
        start_transfer(db, now, actor_user_id, copy, copy.home_branch_id, "return_home", holidays)
        return
    if copy.status != "available":
        set_status(copy, "available")


def _make_ready_or_route(
    db: Session,
    copy: Copy,
    reservation: Reservation,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    """The copy is held at once if it is at the pickup branch, otherwise it is sent there."""
    if reservation.pickup_branch_id == copy.current_branch_id:
        make_ready(db, now, reservation, copy, holidays, actor_user_id)
    else:
        _send_in_transit(db, copy, reservation, now, holidays, actor_user_id)


def _send_in_transit(
    db: Session,
    copy: Copy,
    reservation: Reservation,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor_user_id: int | None,
) -> None:
    reservation.status = STATUS_IN_TRANSIT
    reservation.copy_id = copy.id
    start_transfer(db, now, actor_user_id, copy, reservation.pickup_branch_id, "reservation", holidays, reservation.id)
    _emit(db, now, "reservation_in_transit", reservation, actor_user_id)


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
    ignore_copy_ids: Collection[int] = (),
) -> Reservation:
    """LIB-RES-01, LIB-RES-02, LIB-RES-05. ``ignore_copy_ids``: copies that are not yet released (LIB-SUG-33); they
    do not count for check 7 and are not assigned at once."""
    branch, _book, member = _load_references(db, member_id, book_id, pickup_branch_id)
    _check_can_reserve(db, now.date(), branch, member, book_id, ignore_copy_ids)

    reservation = Reservation(
        book_id=book_id, member_id=member_id, pickup_branch_id=pickup_branch_id, status=STATUS_WAITING, created_at=now
    )
    db.add(reservation)
    db.flush()
    _emit(db, now, "reservation_created", reservation, actor.id)

    _assign_available_copies(db, now, actor, holidays, book_id, ignore_copy_ids)
    return reservation


def _load_references(db: Session, member_id: int, book_id: int, pickup_branch_id: int) -> tuple[Branch, Book, Member]:
    """The addressed branch, book and member; a missing one is a 404 (LIB-COM-29), checked in this order."""
    branch = db.get(Branch, pickup_branch_id)
    if branch is None:
        raise reference_not_found("pickup_branch_id", pickup_branch_id)
    book = db.get(Book, book_id)
    if book is None:
        raise reference_not_found("book_id", book_id)
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)
    return branch, book, member


def _has_lendable_copy(db: Session, book_id: int) -> bool:
    stmt = sa.select(Copy.id).where(Copy.book_id == book_id, Copy.status.not_in(GONE_STATUSES)).limit(1)
    return db.scalar(stmt) is not None


def _has_active_reservation(db: Session, member_id: int, book_id: int) -> bool:
    stmt = sa.select(Reservation.id).where(
        Reservation.member_id == member_id, Reservation.book_id == book_id, Reservation.status.in_(ACTIVE_STATUSES)
    )
    return db.scalar(stmt.limit(1)) is not None


def _has_open_loan_for_book(db: Session, member_id: int, book_id: int) -> bool:
    stmt = (
        sa.select(Loan.id)
        .join(Copy, Copy.id == Loan.copy_id)
        .where(Loan.member_id == member_id, Loan.status == "open", Copy.book_id == book_id)
    )
    return db.scalar(stmt.limit(1)) is not None


def _copy_available_at_branch(db: Session, book_id: int, branch_id: int, ignore_copy_ids: Collection[int]) -> bool:
    stmt = sa.select(Copy.id).where(
        Copy.book_id == book_id,
        Copy.status == "available",
        Copy.condition != "fragile",  # LIB-PRE-30
        Copy.current_branch_id == branch_id,
        Copy.id.not_in(ignore_copy_ids),
    )
    return db.scalar(stmt.limit(1)) is not None


def _check_can_reserve(
    db: Session,
    today: datetime.date,
    branch: Branch,
    member: Member,
    book_id: int,
    ignore_copy_ids: Collection[int],
) -> None:
    """The 409 checks of LIB-RES-01 and LIB-RES-02; the first failing one decides."""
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
    if not _has_lendable_copy(db, book_id):
        raise Conflict("The book has no copy that can be lent", code="BOOK_NOT_LENDABLE", details={"book_id": book_id})
    if _has_active_reservation(db, member.id, book_id):
        raise Conflict(
            "The member already has an active reservation for this book",
            code="DUPLICATE_RESERVATION",
            details={"book_id": book_id},
        )
    if _has_open_loan_for_book(db, member.id, book_id):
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
    if _copy_available_at_branch(db, book_id, branch.id, ignore_copy_ids):
        raise Conflict(
            "A copy is available at the pickup branch",
            code="COPY_AVAILABLE_AT_BRANCH",
            details={"pickup_branch_id": branch.id},
        )


def _assign_available_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    book_id: int,
    ignore_copy_ids: Collection[int],
) -> None:
    """LIB-RES-05: a copy that is available at another branch is assigned at once."""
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
        if _first_waiting(db, book_id) is None:
            break
        release_copy(db, copy, now, holidays, actor.id)


# --- closing -------------------------------------------------------------------------


def _held_copy(db: Session, reservation: Reservation) -> Copy | None:
    return db.get(Copy, reservation.copy_id) if reservation.copy_id is not None else None


def _close(
    db: Session, now: datetime.datetime, reservation: Reservation, status: str, cancel_reason: str | None = None
) -> Copy | None:
    """Set the closing fields of the reservation; returns the copy it held (only if it was ``ready``)."""
    held = _held_copy(db, reservation) if reservation.status == STATUS_READY else None
    reservation.status = status
    reservation.closed_at = now
    if cancel_reason is not None:
        reservation.cancel_reason = cancel_reason
    return held


def _cancel(
    db: Session, now: datetime.datetime, actor_user_id: int | None, reservation: Reservation, reason: str
) -> Copy | None:
    """Mark the reservation cancelled; returns the held copy that must be released (if it was ``ready``)."""
    held = _close(db, now, reservation, STATUS_CANCELLED, reason)
    _emit(db, now, "reservation_cancelled", reservation, actor_user_id, reason=reason)
    return held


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
    held: list[Copy] = []
    for reservation in active:
        copy = _cancel(db, now, actor.id, reservation, "member_deactivated")
        if copy is not None:
            held.append(copy)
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
    copy = _close(db, now, reservation, STATUS_EXPIRED)
    _emit(db, now, "reservation_expired", reservation, actor_user_id)
    if copy is not None:
        release_copy(db, copy, now, holidays, actor_user_id)


def _is_stale(reservation: Reservation, today: datetime.date) -> bool:
    return reservation.status == STATUS_READY and reservation.hold_until is not None and today > reservation.hold_until


def process_expired(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]
) -> int:
    """LIB-RES-11: expire every ``ready`` reservation whose hold has passed."""
    stale = db.scalars(
        sa.select(Reservation)
        .where(Reservation.status == STATUS_READY, Reservation.hold_until < now.date())
        .order_by(Reservation.book_id, *_QUEUE_ORDER)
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
        sa.select(Reservation).where(Reservation.copy_id == copy.id, Reservation.status == STATUS_READY)
    )
    if reservation is not None and _is_stale(reservation, now.date()):
        _expire(db, now, actor_user_id, holidays, reservation)


# --- lending -------------------------------------------------------------------------


def hold_belongs_to_member(db: Session, now: datetime.datetime, copy: Copy, member: Member) -> bool:
    """LIB-LOAN-05 step 6: the ``on_hold`` copy is held by a ``ready`` reservation of the member that has not
    passed ``hold_until`` (callers expire stale holds first, LIB-RES-11)."""
    reservation = db.scalar(
        sa.select(Reservation).where(
            Reservation.copy_id == copy.id, Reservation.member_id == member.id, Reservation.status == STATUS_READY
        )
    )
    return reservation is not None and not _is_stale(reservation, now.date())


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
    if _is_stale(reservation, now.date()):  # a hold past its date is expired, not fulfilled
        _expire(db, now, actor_user_id, holidays, reservation)
        return
    held = _close(db, now, reservation, STATUS_FULFILLED)
    _emit(db, now, "reservation_fulfilled", reservation, actor_user_id, lent_copy_id=copy.id)
    if held is not None and held.id != copy.id:
        release_copy(db, held, now, holidays, actor_user_id)
