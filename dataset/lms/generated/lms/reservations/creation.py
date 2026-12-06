"""Creating reservations (LIB-RES-01, LIB-RES-02, LIB-RES-05)."""

from __future__ import annotations

import datetime
from collections.abc import Collection, Container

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
from lms.reservations.models import ACTIVE_STATUSES, Reservation
from lms.reservations.queries import count_active, first_waiting
from lms.reservations.release import release_copy

RESERVATION_LIMIT = 3


def _check_can_reserve(
    db: Session,
    today: datetime.date,
    branch: Branch,
    member: Member,
    book_id: int,
    ignore_copy_ids: Collection[int],
) -> None:
    """The 409 checks of LIB-RES-02, in their specified order."""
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
    duplicate = sa.select(Reservation.id).where(
        Reservation.member_id == member.id, Reservation.book_id == book_id, Reservation.status.in_(ACTIVE_STATUSES)
    )
    if db.scalar(duplicate.limit(1)) is not None:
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
        book_id=book_id, member_id=member_id, pickup_branch_id=pickup_branch_id, status="waiting", created_at=now
    )
    db.add(reservation)
    db.flush()
    emit(db, now, "reservation_created", reservation, actor.id)
    _assign_available_copies(db, now, actor, holidays, book_id, ignore_copy_ids)
    return reservation
