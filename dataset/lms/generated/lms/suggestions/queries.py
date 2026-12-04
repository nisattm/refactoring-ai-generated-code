"""Lookups and list queries of suggestions and their supporters (LIB-SUG-10 to LIB-SUG-12)."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.isbn import normalize_isbn
from lms.core.errors import NotFound, ValidationFailed, reference_not_found
from lms.core.text import normalize
from lms.members.models import Member
from lms.suggestions.models import OPEN_STATUSES, Suggestion, Support
from lms.suggestions.scoring import score_expr
from lms.suggestions.viewer import Viewer


def suggestion_not_found(suggestion_id: int) -> NotFound:
    return NotFound(
        f"Suggestion {suggestion_id} does not exist", details={"resource": "suggestion", "id": suggestion_id}
    )


def get_suggestion_or_404(db: Session, suggestion_id: int) -> Suggestion:
    suggestion = db.get(Suggestion, suggestion_id)
    if suggestion is None:
        raise suggestion_not_found(suggestion_id)
    return suggestion


def get_member_or_reference_404(db: Session, member_id: int) -> Member:
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)
    return member


def list_stmt(
    viewer: Viewer,
    *,
    status: str | None,
    branch_id: int | None,
    member_id: int | None,
    q: str | None,
    isbn: str | None,
) -> sa.Select[tuple[Suggestion]]:
    """LIB-SUG-12."""
    stmt = sa.select(Suggestion).order_by(score_expr().desc(), Suggestion.submitted_at, Suggestion.id)
    if not viewer.is_staff:
        stmt = stmt.where(Suggestion.status.in_(OPEN_STATUSES))
    elif member_id is not None:
        stmt = stmt.where(Suggestion.member_id == member_id)
    if status is not None:
        stmt = stmt.where(Suggestion.status == status)
    if branch_id is not None:
        stmt = stmt.where(Suggestion.branch_id == branch_id)
    needle = normalize(q.strip()) if q is not None else ""
    if needle:
        stmt = stmt.where(
            sa.or_(
                sa.func.lms_normalize(Suggestion.title).contains(needle, autoescape=True),
                sa.func.lms_normalize(Suggestion.author_text).contains(needle, autoescape=True),
            )
        )
    if isbn is not None:
        try:
            stmt = stmt.where(Suggestion.isbn == normalize_isbn(isbn.strip()))
        except ValueError as exc:
            raise ValidationFailed.single("isbn", str(exc)) from None
    return stmt


def own_and_supported(db: Session, member_id: int) -> tuple[list[Suggestion], list[Suggestion]]:
    """LIB-SUG-11: all suggestions of the member and the open ones the member supports, newest first."""
    own = list(db.scalars(sa.select(Suggestion).where(Suggestion.member_id == member_id).order_by(Suggestion.id.desc())))
    supported = list(
        db.scalars(
            sa.select(Suggestion)
            .join(Support, Support.suggestion_id == Suggestion.id)
            .where(Support.member_id == member_id, Suggestion.status.in_(OPEN_STATUSES))
            .order_by(Suggestion.id.desc())
        )
    )
    return own, supported


def supporters_stmt(suggestion_id: int) -> sa.Select[Any]:
    """LIB-SUG-10."""
    return (
        sa.select(Support, Member)
        .join(Member, Member.id == Support.member_id)
        .where(Support.suggestion_id == suggestion_id)
        .order_by(Support.created_at, Support.member_id)
    )


def supporters_of(db: Session, suggestion_id: int) -> list[Support]:
    """The supports of a suggestion in support order."""
    return list(
        db.scalars(
            sa.select(Support).where(Support.suggestion_id == suggestion_id).order_by(Support.created_at, Support.id)
        )
    )


def supporter_count(db: Session, suggestion_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(Support).where(Support.suggestion_id == suggestion_id)
    return db.scalar(stmt) or 0
