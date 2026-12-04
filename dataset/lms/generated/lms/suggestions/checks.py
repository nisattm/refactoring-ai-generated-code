"""Business-rule and validation checks shared by the suggestion operations."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.catalog.service import is_lendable
from lms.core.errors import Conflict, ValidationFailed
from lms.members.models import Member
from lms.suggestions import rules
from lms.suggestions.models import OPEN_STATUSES, Suggestion


def invalid_status(suggestion: Suggestion, action: str) -> Conflict:
    """LIB-SUG-46 and the other ``INVALID_SUGGESTION_STATUS`` cases."""
    return Conflict(
        f"Suggestion {suggestion.id} has status {suggestion.status}: {action} is not allowed",
        code="INVALID_SUGGESTION_STATUS",
        details={"id": suggestion.id, "status": suggestion.status},
    )


def check_status(suggestion: Suggestion, allowed: tuple[str, ...], action: str) -> None:
    if suggestion.status not in allowed:
        raise invalid_status(suggestion, action)


def check_may_take_part(member: Member) -> None:
    """LIB-SUG-03 steps 1 and 2, LIB-SUG-07."""
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if member.membership_type == "guest":
        raise Conflict(
            "Guests cannot suggest or support books",
            code="MEMBERSHIP_TYPE_NOT_ALLOWED",
            details={"membership_type": member.membership_type},
        )


def require_known_branch(db: Session, branch_id: int) -> Branch:
    """An unknown branch is a ``422`` here (LIB-SUG-01)."""
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise ValidationFailed.single("branch_id", f"branch {branch_id} does not exist")
    return branch


def check_year(year: int | None, today: datetime.date) -> None:
    if year is not None and year > today.year:
        raise ValidationFailed.single(
            "publication_year", f"publication_year must be between {rules.MIN_YEAR} and {today.year}"
        )


def check_branch_active(branch: Branch) -> None:
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive",
            code="BRANCH_INACTIVE",
            details={"field": "branch_id", "id": branch.id},
        )


def check_isbn_free(db: Session, isbn: str, own_id: int | None) -> None:
    """LIB-SUG-03 steps 5 and 6."""
    book_id = db.scalar(sa.select(Book.id).where(Book.isbn == isbn))
    if book_id is not None and is_lendable(db, book_id):
        raise Conflict(
            "The library already owns this book", code="BOOK_ALREADY_OWNED", details={"book_id": book_id}
        )
    stmt = sa.select(Suggestion.id).where(Suggestion.isbn == isbn, Suggestion.status.in_(OPEN_STATUSES))
    if own_id is not None:
        stmt = stmt.where(Suggestion.id != own_id)
    duplicate = db.scalar(stmt.order_by(Suggestion.id).limit(1))
    if duplicate is not None:
        raise Conflict(
            "An open suggestion for this ISBN exists", code="DUPLICATE_SUGGESTION", details={"suggestion_id": duplicate}
        )


def check_not_recently_rejected(db: Session, member_id: int, isbn: str, today: datetime.date) -> None:
    """LIB-SUG-03 step 7."""
    last = db.scalar(
        sa.select(sa.func.max(Suggestion.reviewed_at)).where(
            Suggestion.member_id == member_id, Suggestion.isbn == isbn, Suggestion.status == "rejected"
        )
    )
    if last is None:
        return
    until = last.date() + datetime.timedelta(days=rules.REJECTED_DAYS)
    if today < until:
        raise Conflict(
            "The same ISBN was rejected recently",
            code="SUGGESTION_RECENTLY_REJECTED",
            details={"until": until.isoformat()},
        )
