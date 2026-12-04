"""Suggesting, changing, withdrawing and supporting (LIB-SUG-01 to LIB-SUG-14, LIB-SUG-46).

This module is the entry point of the API layer: besides the operations defined here it re-exports the reading
side (``queries``, ``presentation``, ``viewer``) and the checks the endpoints run before an operation."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound
from lms.members.models import Member
from lms.suggestions import checks, queries, rules, usage
from lms.suggestions.checks import check_year, require_known_branch
from lms.suggestions.journal import record_suggestion_event
from lms.suggestions.models import Suggestion, Support
from lms.suggestions.presentation import member_suggestions, supporter_out, to_out, to_outs
from lms.suggestions.queries import (
    get_member_or_reference_404,
    get_suggestion_or_404,
    list_stmt,
    supporters_stmt,
)
from lms.suggestions.viewer import STAFF, Viewer

__all__ = [
    "STAFF",
    "Viewer",
    "check_year",
    "get_member_or_reference_404",
    "get_suggestion_or_404",
    "list_stmt",
    "member_suggestions",
    "remove_support",
    "require_known_branch",
    "suggest",
    "support",
    "supporter_out",
    "supporters_stmt",
    "to_out",
    "to_outs",
    "update",
    "withdraw",
]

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
    checks.check_may_take_part(member)
    checks.check_branch_active(branch)
    limit = rules.OPEN_LIMITS[member.membership_type]
    if usage.open_count(db, member.id) >= limit:
        raise Conflict(
            "The member has reached the limit of open suggestions",
            code="SUGGESTION_LIMIT_REACHED",
            details={"limit": limit},
        )
    if isbn is not None:
        checks.check_isbn_free(db, isbn, None)
        checks.check_not_recently_rejected(db, member.id, isbn, now.date())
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
    checks.check_status(suggestion, ("submitted",), "change")
    if "branch_id" in fields and fields["branch_id"] != suggestion.branch_id:
        checks.check_branch_active(db.get(Branch, fields["branch_id"]))  # type: ignore[arg-type]
    isbn = fields.get("isbn")
    if isbn is not None and isbn != suggestion.isbn:
        checks.check_isbn_free(db, isbn, suggestion.id)
    diff = changes({name: getattr(suggestion, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(suggestion, name, value)
    if diff:
        record_suggestion_event(db, now, actor.id, "suggestion_updated", suggestion.id, diff)
    return suggestion


def withdraw(db: Session, now: datetime.datetime, actor: User, suggestion: Suggestion, *, by_member: bool) -> Suggestion:
    """LIB-SUG-06, LIB-SUG-14."""
    checks.check_status(suggestion, ("submitted",) if by_member else ("submitted", "approved"), "withdraw")
    if by_member:
        supporters = queries.supporter_count(db, suggestion.id)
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


def _find_support(db: Session, suggestion_id: int, member_id: int) -> Support | None:
    return db.scalar(sa.select(Support).where(Support.suggestion_id == suggestion_id, Support.member_id == member_id))


def support(
    db: Session, now: datetime.datetime, actor: User, member: Member, suggestion: Suggestion, reserve_on_arrival: bool
) -> Support:
    """LIB-SUG-07, LIB-SUG-13."""
    checks.check_may_take_part(member)
    if not suggestion.is_open:
        raise checks.invalid_status(suggestion, "support")
    if suggestion.member_id == member.id:
        raise Conflict("A member cannot support their own suggestion", code="CANNOT_SUPPORT_OWN")
    if _find_support(db, suggestion.id, member.id) is not None:
        raise Conflict("The member already supports this suggestion", code="ALREADY_SUPPORTED")
    if usage.supported_count(db, member.id) >= rules.SUPPORT_LIMIT:
        raise Conflict(
            "The member has reached the limit of supported suggestions",
            code="SUPPORT_LIMIT_REACHED",
            details={"limit": rules.SUPPORT_LIMIT},
        )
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
    row = _find_support(db, suggestion.id, member.id)
    if row is None:
        raise NotFound(
            "The member does not support this suggestion",
            details={"resource": "support", "suggestion_id": suggestion.id, "member_id": member.id},
        )
    if not suggestion.is_open:
        raise checks.invalid_status(suggestion, "stop supporting")
    db.delete(row)
    db.flush()
    record_suggestion_event(db, now, actor.id, "suggestion_support_removed", suggestion.id, {"member_id": member.id})
