"""Suggesting, changing, withdrawing and supporting.

The reading side lives in ``views`` and the validation rules in ``checks``; their public names are re-exported here,
because the other files of the package and the API layer import them from this module.
"""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, reference_not_found
from lms.members.models import Member
from lms.suggestions import rules, usage
from lms.suggestions.checks import (
    check_branch_active,
    check_isbn_free,
    check_may_take_part,
    check_recently_rejected,
    check_year,
    invalid_status,
    require_known_branch,
)
from lms.suggestions.common import apply_fields, not_found, record_suggestion_event, resource_not_found
from lms.suggestions.models import Suggestion, Support
from lms.suggestions.views import (
    STAFF,
    Figures,
    Viewer,
    list_stmt,
    member_suggestions,
    score_expr,
    stats,
    supporter_out,
    supporters_of,
    supporters_stmt,
    to_out,
    to_outs,
)

__all__ = [
    "STAFF",
    "Figures",
    "Viewer",
    "check_may_take_part",
    "check_year",
    "get_member_or_reference_404",
    "get_suggestion_or_404",
    "invalid_status",
    "list_stmt",
    "member_suggestions",
    "remove_support",
    "require_known_branch",
    "score_expr",
    "stats",
    "suggest",
    "supporter_out",
    "supporters_of",
    "supporters_stmt",
    "support",
    "to_out",
    "to_outs",
    "update",
    "withdraw",
]


def get_suggestion_or_404(db: Session, suggestion_id: int) -> Suggestion:
    suggestion = db.get(Suggestion, suggestion_id)
    if suggestion is None:
        raise resource_not_found("suggestion", suggestion_id)
    return suggestion


def get_member_or_reference_404(db: Session, member_id: int) -> Member:
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)
    return member


def _event(
    db: Session, now: datetime.datetime, actor: User, event: str, suggestion: Suggestion, details: dict[str, Any]
) -> None:
    record_suggestion_event(db, now, actor.id, event, suggestion.id, details)


# --- suggest, change, withdraw ------------------------------------------------------------------


def _require_may_suggest(db: Session, member: Member, branch: Branch, isbn: str | None, today: datetime.date) -> None:
    """The member may suggest a book for the branch: active member, active branch, below the limit of open
    suggestions, and an ISBN that is not owned, not suggested and not rejected recently."""
    check_may_take_part(member)
    check_branch_active(branch)
    limit = rules.OPEN_LIMITS[member.membership_type]
    if usage.open_count(db, member.id) >= limit:
        raise Conflict(
            "The member has reached the limit of open suggestions",
            code="SUGGESTION_LIMIT_REACHED",
            details={"limit": limit},
        )
    if isbn is not None:
        check_isbn_free(db, isbn, None)
        check_recently_rejected(db, member.id, isbn, today)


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
    _require_may_suggest(db, member, branch, isbn, now.date())
    suggestion = Suggestion(
        member_id=member.id,
        title=title,
        author_text=author_text,
        isbn=isbn,
        publication_year=publication_year,
        reason=reason,
        branch_id=branch.id,
        status=rules.SUBMITTED,
        review_note="",
        submitted_at=now,
    )
    db.add(suggestion)
    db.flush()
    _event(
        db,
        now,
        actor,
        "suggestion_submitted",
        suggestion,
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


def _validate_update(db: Session, suggestion: Suggestion, fields: dict[str, Any]) -> None:
    if not suggestion.is_submitted:
        raise invalid_status(suggestion, "change")
    if "branch_id" in fields and fields["branch_id"] != suggestion.branch_id:
        check_branch_active(require_known_branch(db, fields["branch_id"]))
    isbn = fields.get("isbn")
    if isbn is not None and isbn != suggestion.isbn:
        check_isbn_free(db, isbn, suggestion.id)


def update(
    db: Session, now: datetime.datetime, actor: User, suggestion: Suggestion, fields: dict[str, Any]
) -> Suggestion:
    """Change a submitted suggestion. ``fields`` holds only the fields present in the request."""
    _validate_update(db, suggestion, fields)
    diff = apply_fields(suggestion, fields)
    if diff:
        _event(db, now, actor, "suggestion_updated", suggestion, diff)
    return suggestion


def _check_few_supporters(db: Session, suggestion: Suggestion) -> None:
    """A member cannot withdraw a suggestion that has ``SUPPORTERS_TO_KEEP`` supporters or more."""
    supporters = db.scalar(
        sa.select(sa.func.count()).select_from(Support).where(Support.suggestion_id == suggestion.id)
    )
    if (supporters or 0) >= rules.SUPPORTERS_TO_KEEP:
        raise Conflict(
            "The suggestion has too many supporters to be withdrawn by the member",
            code="SUGGESTION_HAS_SUPPORTERS",
            details={"id": suggestion.id, "supporters": supporters},
        )


def withdraw(
    db: Session, now: datetime.datetime, actor: User, suggestion: Suggestion, *, by_member: bool
) -> Suggestion:
    """Withdraw a suggestion. A member may withdraw only submitted suggestions with few supporters; staff may also
    withdraw approved ones. The reason is ``member_request`` in both cases."""
    if by_member:
        allowed = rules.WITHDRAW_STATUSES_BY_MEMBER
    else:
        allowed = rules.WITHDRAW_STATUSES_BY_STAFF
    if suggestion.status not in allowed:
        raise invalid_status(suggestion, "withdraw")
    if by_member:
        _check_few_supporters(db, suggestion)
    old = suggestion.status
    suggestion.withdraw(rules.WITHDRAW_MEMBER_REQUEST)
    _event(
        db,
        now,
        actor,
        "suggestion_withdrawn",
        suggestion,
        {"status": {"old": old, "new": rules.WITHDRAWN}, "withdraw_reason": rules.WITHDRAW_MEMBER_REQUEST},
    )
    return suggestion


# --- support ----------------------------------------------------------------------------------


def _require_may_support(db: Session, member: Member, suggestion: Suggestion) -> None:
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
    if usage.supported_count(db, member.id) >= rules.SUPPORT_LIMIT:
        raise Conflict(
            "The member has reached the limit of supported suggestions",
            code="SUPPORT_LIMIT_REACHED",
            details={"limit": rules.SUPPORT_LIMIT},
        )


def support(
    db: Session, now: datetime.datetime, actor: User, member: Member, suggestion: Suggestion, reserve_on_arrival: bool
) -> Support:
    _require_may_support(db, member, suggestion)
    row = Support(
        suggestion_id=suggestion.id, member_id=member.id, reserve_on_arrival=reserve_on_arrival, created_at=now
    )
    db.add(row)
    db.flush()
    _event(
        db,
        now,
        actor,
        "suggestion_supported",
        suggestion,
        {"member_id": member.id, "reserve_on_arrival": reserve_on_arrival},
    )
    return row


def remove_support(db: Session, now: datetime.datetime, actor: User, member: Member, suggestion: Suggestion) -> None:
    row = db.scalar(
        sa.select(Support).where(Support.suggestion_id == suggestion.id, Support.member_id == member.id)
    )
    if row is None:
        raise not_found(
            "The member does not support this suggestion",
            "support",
            suggestion_id=suggestion.id,
            member_id=member.id,
        )
    if not suggestion.is_open:
        raise invalid_status(suggestion, "stop supporting")
    db.delete(row)
    db.flush()
    _event(db, now, actor, "suggestion_support_removed", suggestion, {"member_id": member.id})
