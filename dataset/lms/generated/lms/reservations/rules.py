"""Business-rule checks for creating a reservation (LIB-RES-01, LIB-RES-02), in their specified order."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.catalog.status import GONE_STATUSES
from lms.core.errors import Conflict
from lms.loans.models import Loan
from lms.members.models import Member
from lms.reservations import queries

RESERVATION_LIMIT = 3


def _exists(db: Session, stmt: sa.Select) -> bool:
    return db.scalar(stmt.limit(1)) is not None


def check_can_reserve(db: Session, today: datetime.date, member: Member, book_id: int, branch: Branch) -> None:
    """Raise the ``Conflict`` of the first violated rule; all referenced entities exist."""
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

    lendable = sa.select(Copy.id).where(Copy.book_id == book_id, Copy.status.not_in(GONE_STATUSES))
    if not _exists(db, lendable):
        raise Conflict("The book has no copy that can be lent", code="BOOK_NOT_LENDABLE", details={"book_id": book_id})

    if queries.active_for_member_and_book(db, member.id, book_id) is not None:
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
    if _exists(db, borrowed):
        raise Conflict(
            "The member has already borrowed a copy of this book",
            code="ALREADY_BORROWED",
            details={"book_id": book_id},
        )

    if queries.count_active(db, member.id) >= RESERVATION_LIMIT:
        raise Conflict(
            "The member has reached the reservation limit",
            code="RESERVATION_LIMIT_REACHED",
            details={"limit": RESERVATION_LIMIT},
        )

    at_pickup = sa.select(Copy.id).where(
        Copy.book_id == book_id, Copy.status == "available", Copy.current_branch_id == branch.id
    )
    if _exists(db, at_pickup):
        raise Conflict(
            "A copy is available at the pickup branch",
            code="COPY_AVAILABLE_AT_BRANCH",
            details={"pickup_branch_id": branch.id},
        )
