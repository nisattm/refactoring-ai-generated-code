"""Suggesting, changing, withdrawing and supporting (LIB-SUG-01 to LIB-SUG-14, LIB-SUG-46)."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.catalog.service import is_lendable
from lms.core.errors import Conflict, NotFound, ValidationFailed, reference_not_found
from lms.members.models import Member
from lms.suggestions import rules
from lms.suggestions.journal import record_suggestion_event
from lms.suggestions.models import OPEN_STATUSES, REVIEWABLE_STATUSES, Suggestion, Support
from lms.suggestions.usage import open_count, supported_count

# The reading side lives in ``views``; the API layer reaches it through this module.
from lms.suggestions.views import (  # noqa: F401
    STAFF,
    Viewer,
    list_stmt,
    member_suggestions,
    supporter_out,
    supporters_stmt,
    to_out,
    to_outs,
)

# --- lookups ----------------------------------------------------------------------------------


def get_suggestion_or_404(db: Session, suggestion_id: int) -> Suggestion:
    suggestion = db.get(Suggestion, suggestion_id)
    if suggestion is None:
        raise NotFound(
            f"Suggestion {suggestion_id} does not exist", details={"resource": "suggestion", "id": suggestion_id}
        )
    return suggestion


def get_member_or_reference_404(db: Session, member_id: int) -> Member:
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)
    return member


def require_known_branch(db: Session, branch_id: int) -> Branch:
    """An unknown branch is a ``422`` here (LIB-SUG-01)."""
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise ValidationFailed.single("branch_id", f"branch {branch_id} does not exist")
    return branch


# --- checks ---------------------------------------------------------------------------------


def invalid_status(suggestion: Suggestion, action: str) -> Conflict:
    """LIB-SUG-46 and the other ``INVALID_SUGGESTION_STATUS`` cases."""
    return Conflict(
        f"Suggestion {suggestion.id} has status {suggestion.status}: {action} is not allowed",
        code="INVALID_SUGGESTION_STATUS",
        details={"id": suggestion.id, "status": suggestion.status},
    )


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


def check_year(year: int | None, today: datetime.date) -> None:
    if year is not None and year > today.year:
        raise ValidationFailed.single(
            "publication_year", f"publication_year must be between {rules.MIN_YEAR} and {today.year}"
        )


def _check_branch_active(branch: Branch) -> None:
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive",
            code="BRANCH_INACTIVE",
            details={"field": "branch_id", "id": branch.id},
        )


def _check_isbn_free(db: Session, isbn: str, own_id: int | None) -> None:
    """LIB-SUG-03 steps 5 and 6."""
    book_id = db.scalar(sa.select(Book.id).where(Book.isbn == isbn))
    if book_id is not None and is_lendable(db, book_id):
        raise Conflict("The library already owns this book", code="BOOK_ALREADY_OWNED", details={"book_id": book_id})
    stmt = sa.select(Suggestion.id).where(Suggestion.isbn == isbn, Suggestion.status.in_(OPEN_STATUSES))
    if own_id is not None:
        stmt = stmt.where(Suggestion.id != own_id)
    duplicate = db.scalar(stmt.order_by(Suggestion.id).limit(1))
    if duplicate is not None:
        raise Conflict(
            "An open suggestion for this ISBN exists", code="DUPLICATE_SUGGESTION", details={"suggestion_id": duplicate}
        )


def _check_recently_rejected(db: Session, member_id: int, isbn: str, today: datetime.date) -> None:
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


def _check_open_limit(db: Session, member: Member) -> None:
    """LIB-SUG-03 step 3."""
    limit = rules.OPEN_LIMITS[member.membership_type]
    if open_count(db, member.id) >= limit:
        raise Conflict(
            "The member has reached the limit of open suggestions",
            code="SUGGESTION_LIMIT_REACHED",
            details={"limit": limit},
        )


def _check_support_allowed(db: Session, member: Member, suggestion: Suggestion) -> None:
    """LIB-SUG-07, LIB-SUG-13."""
    check_may_take_part(member)
    if not suggestion.is_open:
        raise invalid_status(suggestion, "support")
    if suggestion.member_id == member.id:
        raise Conflict("A member cannot support their own suggestion", code="CANNOT_SUPPORT_OWN")
    existing = db.scalar(
        sa.select(Support.id).where(Support.suggestion_id == suggestion.id, Support.member_id == member.id)
    )
    if existing is not None:
        raise Conflict("The member already supports this suggestion", code="ALREADY_SUPPORTED")
    if supported_count(db, member.id) >= rules.SUPPORT_LIMIT:
        raise Conflict(
            "The member has reached the limit of supported suggestions",
            code="SUPPORT_LIMIT_REACHED",
            details={"limit": rules.SUPPORT_LIMIT},
        )


# --- suggest, change, withdraw ------------------------------------------------------------------


def suggest(
    db: Session,
    now: datetime.datetime,
    actor: User,
    member: Member,
    branch: Branch,
    *,
    title: str,
    author_text: str,
    isbn: str | None,
    publication_year: int | None,
    reason: str,
) -> Suggestion:
    """LIB-SUG-01, LIB-SUG-03."""
    check_may_take_part(member)
    _check_branch_active(branch)
    _check_open_limit(db, member)
    if isbn is not None:
        _check_isbn_free(db, isbn, None)
        _check_recently_rejected(db, member.id, isbn, now.date())
    suggestion = Suggestion(
        member_id=member.id,
        title=title,
        author_text=author_text,
        isbn=isbn,
        publication_year=publication_year,
        reason=reason,
        branch_id=branch.id,
        status="submitted",
        review_note="",
        submitted_at=now,
    )
    db.add(suggestion)
    db.flush()
    record_suggestion_event(
        db,
        now,
        actor.id,
        "suggestion_submitted",
        suggestion.id,
        {
            "member_id": member.id,
            "title": title,
            "author_text": author_text,
            "isbn": isbn,
            "publication_year": publication_year,
            "reason": reason,
            "branch_id": branch.id,
        },
    )
    return suggestion


def update(
    db: Session, now: datetime.datetime, actor: User, suggestion: Suggestion, fields: dict[str, Any]
) -> Suggestion:
    """LIB-SUG-05. ``fields`` holds only the fields present in the request."""
    if suggestion.status != "submitted":
        raise invalid_status(suggestion, "change")
    if "branch_id" in fields and fields["branch_id"] != suggestion.branch_id:
        _check_branch_active(db.get(Branch, fields["branch_id"]))  # type: ignore[arg-type]
    isbn = fields.get("isbn")
    if isbn is not None and isbn != suggestion.isbn:
        _check_isbn_free(db, isbn, suggestion.id)
    diff = changes({name: getattr(suggestion, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(suggestion, name, value)
    if diff:
        record_suggestion_event(db, now, actor.id, "suggestion_updated", suggestion.id, diff)
    return suggestion


def _supporter_count(db: Session, suggestion_id: int) -> int:
    count = db.scalar(sa.select(sa.func.count()).select_from(Support).where(Support.suggestion_id == suggestion_id))
    return count or 0


def withdraw(db: Session, now: datetime.datetime, actor: User, suggestion: Suggestion, *, by_member: bool) -> Suggestion:
    """LIB-SUG-06, LIB-SUG-14."""
    allowed = ("submitted",) if by_member else REVIEWABLE_STATUSES
    if suggestion.status not in allowed:
        raise invalid_status(suggestion, "withdraw")
    if by_member:
        supporters = _supporter_count(db, suggestion.id)
        if supporters >= rules.SUPPORTERS_TO_KEEP:
            raise Conflict(
                "The suggestion has too many supporters to be withdrawn by the member",
                code="SUGGESTION_HAS_SUPPORTERS",
                details={"id": suggestion.id, "supporters": supporters},
            )
    old = suggestion.status
    suggestion.status = "withdrawn"
    suggestion.withdraw_reason = "member_request"
    record_suggestion_event(
        db,
        now,
        actor.id,
        "suggestion_withdrawn",
        suggestion.id,
        {"status": {"old": old, "new": "withdrawn"}, "withdraw_reason": "member_request"},
    )
    return suggestion


# --- support ----------------------------------------------------------------------------------


def support(
    db: Session, now: datetime.datetime, actor: User, member: Member, suggestion: Suggestion, reserve_on_arrival: bool
) -> Support:
    """LIB-SUG-07, LIB-SUG-13."""
    _check_support_allowed(db, member, suggestion)
    row = Support(
        suggestion_id=suggestion.id, member_id=member.id, reserve_on_arrival=reserve_on_arrival, created_at=now
    )
    db.add(row)
    db.flush()
    record_suggestion_event(
        db,
        now,
        actor.id,
        "suggestion_supported",
        suggestion.id,
        {"member_id": member.id, "reserve_on_arrival": reserve_on_arrival},
    )
    return row


def remove_support(db: Session, now: datetime.datetime, actor: User, member: Member, suggestion: Suggestion) -> None:
    """LIB-SUG-08."""
    row = db.scalar(
        sa.select(Support).where(Support.suggestion_id == suggestion.id, Support.member_id == member.id)
    )
    if row is None:
        raise NotFound(
            "The member does not support this suggestion",
            details={"resource": "support", "suggestion_id": suggestion.id, "member_id": member.id},
        )
    if not suggestion.is_open:
        raise invalid_status(suggestion, "stop supporting")
    db.delete(row)
    db.flush()
    record_suggestion_event(db, now, actor.id, "suggestion_support_removed", suggestion.id, {"member_id": member.id})
