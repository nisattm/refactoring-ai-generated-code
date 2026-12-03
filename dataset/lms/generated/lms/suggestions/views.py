"""Response objects for suggestions and supporters (LIB-SUG-02, LIB-SUG-10, LIB-SUG-11, LIB-SUG-12)."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import format_amount
from lms.core.timeutil import format_datetime
from lms.suggestions.models import OPEN_STATUSES, Suggestion, Support
from lms.suggestions.schemas import SuggestionOut, SupporterOut
from lms.suggestions.scoring import stats
from lms.suggestions.viewer import Viewer


def _optional_datetime(value: Any) -> str | None:
    return format_datetime(value) if value is not None else None


def _common_fields(s: Suggestion, score: int, supporters: int) -> dict[str, Any]:
    return dict(
        id=s.id,
        title=s.title,
        author_text=s.author_text,
        isbn=s.isbn,
        publication_year=s.publication_year,
        reason=s.reason,
        branch_id=s.branch_id,
        status=s.status,
        reject_reason=s.reject_reason,
        review_note=s.review_note,
        book_id=s.book_id,
        quantity=s.quantity,
        estimated_price=format_amount(s.estimated_price) if s.estimated_price is not None else None,
        purchase_order_id=s.purchase_order_id,
        merged_into_id=s.merged_into_id,
        withdraw_reason=s.withdraw_reason,
        submitted_at=format_datetime(s.submitted_at),
        reviewed_at=_optional_datetime(s.reviewed_at),
        ordered_at=_optional_datetime(s.ordered_at),
        available_at=_optional_datetime(s.available_at),
        score=score,
        supporters=supporters,
    )


def _supported_ids(db: Session, suggestions: list[Suggestion], viewer: Viewer) -> set[int]:
    """The suggestions among ``suggestions`` that a member viewer supports."""
    if viewer.is_staff or not suggestions:
        return set()
    return set(
        db.scalars(
            sa.select(Support.suggestion_id).where(
                Support.member_id == viewer.member_id, Support.suggestion_id.in_([s.id for s in suggestions])
            )
        )
    )


def to_outs(db: Session, suggestions: list[Suggestion], viewer: Viewer) -> list[SuggestionOut]:
    figures = stats(db, suggestions)
    supported = _supported_ids(db, suggestions, viewer)
    outs = []
    for s in suggestions:
        fields = _common_fields(s, *figures[s.id])
        if viewer.is_staff:
            fields["member_id"] = s.member_id
        else:
            mine = s.member_id == viewer.member_id
            if mine and not viewer.hide_member_id:
                fields["member_id"] = s.member_id
            fields["mine"] = mine
            fields["supported_by_me"] = s.id in supported
        outs.append(SuggestionOut(**fields))
    return outs


def to_out(db: Session, suggestion: Suggestion, viewer: Viewer) -> SuggestionOut:
    return to_outs(db, [suggestion], viewer)[0]


def member_suggestions(db: Session, member_id: int, viewer: Viewer) -> tuple[list[SuggestionOut], list[SuggestionOut]]:
    """LIB-SUG-11."""
    own = list(db.scalars(sa.select(Suggestion).where(Suggestion.member_id == member_id).order_by(Suggestion.id.desc())))
    supported = list(
        db.scalars(
            sa.select(Suggestion)
            .join(Support, Support.suggestion_id == Suggestion.id)
            .where(Support.member_id == member_id, Suggestion.status.in_(OPEN_STATUSES))
            .order_by(Suggestion.id.desc())
        )
    )
    return to_outs(db, own, viewer), to_outs(db, supported, viewer)


def supporter_out(row: Any) -> SupporterOut:
    support, member = row
    return SupporterOut(
        member_id=member.id,
        full_name=member.full_name,
        membership_type=member.membership_type,
        reserve_on_arrival=support.reserve_on_arrival,
        created_at=format_datetime(support.created_at),
    )
