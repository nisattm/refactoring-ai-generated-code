"""Creating a reservation (LIB-RES-01, LIB-RES-02, LIB-RES-05)."""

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
from lms.reservations.models import WAITING, Reservation
from lms.reservations.queries import count_active, first_waiting, member_has_active_reservation
from lms.reservations.release import release_copy

RESERVATION_LIMIT = 3


def _find_references(db: Session, member_id: int, book_id: int, pickup_branch_id: int) -> tuple[Member, Branch]:
    """LIB-COM-29: unknown ids are reported as 404, in the order branch, book, member."""
    branch = db.get(Branch, pickup_branch_id)
    if branch is None:
        raise reference_not_found("pickup_branch_id", pickup_branch_id)
    if db.get(Book, book_id) is None:
        raise reference_not_found("book_id", book_id)
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)
    return member, branch


def _has_lendable_copy(db: Session, book_id: int) -> bool:
    stmt = sa.select(Copy.id).where(Copy.book_id == book_id, Copy.status.not_in(GONE_STATUSES)).limit(1)
    return db.scalar(stmt) is not None


def _has_open_loan_of_book(db: Session, member_id: int, book_id: int) -> bool:
    stmt = (
        sa.select(Loan.id)
        .join(Copy, Copy.id == Loan.copy_id)
        .where(Loan.member_id == member_id, Loan.status == "open", Copy.book_id == book_id)
    )
    return db.scalar(stmt.limit(1)) is not None


def _has_available_copy_at(db: Session, book_id: int, branch_id: int) -> bool:
    stmt = sa.select(Copy.id).where(
        Copy.book_id == book_id, Copy.status == "available", Copy.current_branch_id == branch_id
    )
    return db.scalar(stmt.limit(1)) is not None


def _ensure_reservable(
    db: Session, today: datetime.date, member: Member, branch: Branch, book_id: int
) -> None:
    """Business rules (409) of LIB-RES-02, in their specified order."""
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
    if member_has_active_reservation(db, member.id, book_id):
        raise Conflict(
            "The member already has an active reservation for this book",
            code="DUPLICATE_RESERVATION",
            details={"book_id": book_id},
        )
    if _has_open_loan_of_book(db, member.id, book_id):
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
    if _has_available_copy_at(db, book_id, branch.id):
        raise Conflict(
            "A copy is available at the pickup branch",
            code="COPY_AVAILABLE_AT_BRANCH",
            details={"pickup_branch_id": branch.id},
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
    member, branch = _find_references(db, member_id, book_id, pickup_branch_id)
    _ensure_reservable(db, now.date(), member, branch, book_id)

    reservation = Reservation(
        book_id=book_id, member_id=member_id, pickup_branch_id=pickup_branch_id, status=WAITING, created_at=now
    )
    db.add(reservation)
    db.flush()
    emit(db, now, "reservation_created", reservation, actor.id)

    _assign_available_copies(db, now, actor, holidays, book_id)
    return reservation
