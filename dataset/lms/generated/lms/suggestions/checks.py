"""Rules that a request must pass before a suggestion is written; each raises the error of the rule it breaks."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.catalog.service import is_lendable
from lms.core.errors import Conflict, ValidationFailed
from lms.members.models import Member
from lms.suggestions import rules
from lms.suggestions.models import Suggestion


def invalid_status(suggestion: Suggestion, action: str, extra: dict[str, Any] | None = None) -> Conflict:
    """The error for an action that the status of the suggestion does not allow; ``extra`` adds to the details."""
    return Conflict(
        f"Suggestion {suggestion.id} has status {suggestion.status}: {action} is not allowed",
        code="INVALID_SUGGESTION_STATUS",
        details={"id": suggestion.id, "status": suggestion.status, **(extra or {})},
    )


def check_may_take_part(member: Member) -> None:
    """A passive member and a guest can neither suggest nor support."""
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if member.membership_type == "guest":
        raise Conflict(
            "Guests cannot suggest or support books",
            code="MEMBERSHIP_TYPE_NOT_ALLOWED",
            details={"membership_type": member.membership_type},
        )


def require_known_branch(db: Session, branch_id: int) -> Branch:
    """An unknown branch is a ``422`` here."""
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
    """The library does not own the book yet and no other open suggestion has the ISBN."""
    book_id = db.scalar(sa.select(Book.id).where(Book.isbn == isbn))
    if book_id is not None and is_lendable(db, book_id):
        raise Conflict("The library already owns this book", code="BOOK_ALREADY_OWNED", details={"book_id": book_id})
    stmt = sa.select(Suggestion.id).where(Suggestion.isbn == isbn, Suggestion.status.in_(rules.OPEN_STATUSES))
    if own_id is not None:
        stmt = stmt.where(Suggestion.id != own_id)
    duplicate = db.scalar(stmt.order_by(Suggestion.id).limit(1))
    if duplicate is not None:
        raise Conflict(
            "An open suggestion for this ISBN exists", code="DUPLICATE_SUGGESTION", details={"suggestion_id": duplicate}
        )


def check_recently_rejected(db: Session, member_id: int, isbn: str, today: datetime.date) -> None:
    """The member's suggestion of the same ISBN was not rejected within the last ``REJECTED_DAYS`` days."""
    last = db.scalar(
        sa.select(sa.func.max(Suggestion.reviewed_at)).where(
            Suggestion.member_id == member_id, Suggestion.isbn == isbn, Suggestion.status == rules.REJECTED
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
