"""Business logic of module 6: reservations (LIB-RES-01 to LIB-RES-14).

This module is the service interface of the reservations module. Creation lives here; queries, the release
procedure (LIB-RES-08) and closing a reservation live in ``queries``, ``release`` and ``lifecycle`` and are
re-exported for the other modules.
"""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book, Copy
from lms.catalog.status import GONE_STATUSES
from lms.core.errors import Conflict, reference_not_found
from lms.loans.models import Loan
from lms.members.models import Member
from lms.reservations.events import emit
from lms.reservations.lifecycle import (
    cancel_for_deactivation,
    cancel_reservation,
    expire_stale_hold,
    fulfil_for_loan,
    hold_belongs_to_member,
    process_expired,
)
from lms.reservations.models import Reservation
from lms.reservations.queries import (
    book_has_active_reservation,
    count_active,
    first_waiting,
    get_reservation_or_404,
    has_active_reservation,
    queue_position,
)
from lms.reservations.release import HOLD_WORKING_DAYS, make_ready, release_copy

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


# --- creation checks (LIB-RES-01, LIB-RES-02), in the order in which they are reported -----------


def _check_branch_active(branch: Branch) -> None:
    if not branch.is_active:  # LIB-BR-04: before all other 409 checks
        raise Conflict(
            f"Branch {branch.code} is inactive",
            code="BRANCH_INACTIVE",
            details={"field": "pickup_branch_id", "id": branch.id},
        )


def _check_member_may_reserve(member: Member, today: datetime.date) -> None:
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")


def _check_book_lendable(db: Session, book_id: int) -> None:
    lendable = sa.select(Copy.id).where(Copy.book_id == book_id, Copy.status.not_in(GONE_STATUSES)).limit(1)
    if db.scalar(lendable) is None:
        raise Conflict("The book has no copy that can be lent", code="BOOK_NOT_LENDABLE", details={"book_id": book_id})


def _check_not_duplicate(db: Session, member_id: int, book_id: int) -> None:
    if has_active_reservation(db, member_id, book_id):
        raise Conflict(
            "The member already has an active reservation for this book",
            code="DUPLICATE_RESERVATION",
            details={"book_id": book_id},
        )


def _check_not_borrowed(db: Session, member_id: int, book_id: int) -> None:
    borrowed = (
        sa.select(Loan.id)
        .join(Copy, Copy.id == Loan.copy_id)
        .where(Loan.member_id == member_id, Loan.status == "open", Copy.book_id == book_id)
    )
    if db.scalar(borrowed.limit(1)) is not None:
        raise Conflict(
            "The member has already borrowed a copy of this book",
            code="ALREADY_BORROWED",
            details={"book_id": book_id},
        )


def _check_below_limit(db: Session, member_id: int) -> None:
    if count_active(db, member_id) >= RESERVATION_LIMIT:
        raise Conflict(
            "The member has reached the reservation limit",
            code="RESERVATION_LIMIT_REACHED",
            details={"limit": RESERVATION_LIMIT},
        )


def _check_no_copy_at_pickup(db: Session, book_id: int, pickup_branch_id: int) -> None:
    at_pickup = sa.select(Copy.id).where(
        Copy.book_id == book_id, Copy.status == "available", Copy.current_branch_id == pickup_branch_id
    )
    if db.scalar(at_pickup.limit(1)) is not None:
        raise Conflict(
            "A copy is available at the pickup branch",
            code="COPY_AVAILABLE_AT_BRANCH",
            details={"pickup_branch_id": pickup_branch_id},
        )


def _assign_available_copies(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], book_id: int
) -> None:
    """LIB-RES-05: a copy that is available at another branch is assigned at once."""
    available = db.scalars(
        sa.select(Copy).where(Copy.book_id == book_id, Copy.status == "available").order_by(Copy.id)
    ).all()
    for copy in available:
        if first_waiting(db, book_id) is None:
            break
        release_copy(db, copy, now, holidays, actor.id)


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

    _check_branch_active(branch)
    _check_member_may_reserve(member, now.date())
    _check_book_lendable(db, book_id)
    _check_not_duplicate(db, member_id, book_id)
    _check_not_borrowed(db, member_id, book_id)
    _check_below_limit(db, member_id)
    _check_no_copy_at_pickup(db, book_id, pickup_branch_id)

    reservation = Reservation(
        book_id=book_id, member_id=member_id, pickup_branch_id=pickup_branch_id, status="waiting", created_at=now
    )
    db.add(reservation)
    db.flush()
    emit(db, now, "reservation_created", reservation, actor.id)
    _assign_available_copies(db, now, actor, holidays, book_id)
    return reservation
