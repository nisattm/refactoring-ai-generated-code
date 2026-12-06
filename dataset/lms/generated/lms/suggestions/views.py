"""Reading suggestions: scores, listing, member views and supporters (LIB-SUG-02, LIB-SUG-10 to LIB-SUG-12)."""

from __future__ import annotations

import dataclasses
import datetime
from collections import defaultdict
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.isbn import normalize_isbn
from lms.core.errors import ValidationFailed
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.core.timeutil import format_datetime
from lms.members.models import Member
from lms.suggestions import rules
from lms.suggestions.models import OPEN_STATUSES, Suggestion, Support
from lms.suggestions.schemas import SuggestionOut, SupporterOut


@dataclasses.dataclass(frozen=True)
class Viewer:
    """Who reads suggestions: staff see everything; a member sees ``mine`` and ``supported_by_me`` and no
    ``member_id`` of other members' suggestions (LIB-SUG-02, LIB-SUG-12)."""

    member_id: int | None = None  # None for staff
    hide_member_id: bool = False

    @property
    def is_staff(self) -> bool:
        return self.member_id is None


STAFF = Viewer()


# --- scores ---------------------------------------------------------------------------------


def _weight_case() -> Any:
    return sa.case(rules.WEIGHTS, value=Member.membership_type, else_=0)


def score_expr() -> Any:
    """LIB-SUG-12: the score of a suggestion as an SQL expression, for ordering."""
    owner = sa.select(_weight_case()).where(Member.id == Suggestion.member_id).correlate(Suggestion).scalar_subquery()
    supporters = (
        sa.select(sa.func.coalesce(sa.func.sum(_weight_case()), 0))
        .select_from(Support)
        .join(Member, Member.id == Support.member_id)
        .where(Support.suggestion_id == Suggestion.id)
        .correlate(Suggestion)
        .scalar_subquery()
    )
    return sa.func.coalesce(owner, 0) + supporters


def stats(db: Session, suggestions: list[Suggestion]) -> dict[int, tuple[int, int]]:
    """``{suggestion_id: (score, supporters)}`` (LIB-SUG-02)."""
    if not suggestions:
        return {}
    ids = [s.id for s in suggestions]
    score: dict[int, int] = defaultdict(int)
    count: dict[int, int] = defaultdict(int)
    owners = db.execute(
        sa.select(Member.id, Member.membership_type).where(Member.id.in_({s.member_id for s in suggestions}))
    )
    type_of = dict(owners.all())
    for s in suggestions:
        score[s.id] += rules.WEIGHTS.get(type_of[s.member_id], 0)
    rows = db.execute(
        sa.select(Support.suggestion_id, Member.membership_type)
        .join(Member, Member.id == Support.member_id)
        .where(Support.suggestion_id.in_(ids))
    )
    for suggestion_id, membership_type in rows:
        score[suggestion_id] += rules.WEIGHTS.get(membership_type, 0)
        count[suggestion_id] += 1
    return {i: (score[i], count[i]) for i in ids}


# --- output ---------------------------------------------------------------------------------


def _amount_text(amount: Decimal | None) -> str | None:
    return None if amount is None else format_amount(amount)


def _time_text(value: datetime.datetime | None) -> str | None:
    return None if value is None else format_datetime(value)


def _common_fields(suggestion: Suggestion, score: int, supporters: int) -> dict[str, Any]:
    """The fields every reader sees."""
    return dict(
        id=suggestion.id,
        title=suggestion.title,
        author_text=suggestion.author_text,
        isbn=suggestion.isbn,
        publication_year=suggestion.publication_year,
        reason=suggestion.reason,
        branch_id=suggestion.branch_id,
        status=suggestion.status,
        reject_reason=suggestion.reject_reason,
        review_note=suggestion.review_note,
        book_id=suggestion.book_id,
        quantity=suggestion.quantity,
        estimated_price=_amount_text(suggestion.estimated_price),
        purchase_order_id=suggestion.purchase_order_id,
        merged_into_id=suggestion.merged_into_id,
        withdraw_reason=suggestion.withdraw_reason,
        submitted_at=format_datetime(suggestion.submitted_at),
        reviewed_at=_time_text(suggestion.reviewed_at),
        ordered_at=_time_text(suggestion.ordered_at),
        available_at=_time_text(suggestion.available_at),
        score=score,
        supporters=supporters,
    )


def _supported_ids(db: Session, suggestions: list[Suggestion], viewer: Viewer) -> set[int]:
    """The ids among ``suggestions`` that the member behind ``viewer`` supports."""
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
        score, supporters = figures[s.id]
        fields = _common_fields(s, score, supporters)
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


# --- queries --------------------------------------------------------------------------------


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


def supporters_stmt(suggestion_id: int) -> sa.Select[Any]:
    """LIB-SUG-10."""
    return (
        sa.select(Support, Member)
        .join(Member, Member.id == Support.member_id)
        .where(Support.suggestion_id == suggestion_id)
        .order_by(Support.created_at, Support.member_id)
    )


def supporter_out(row: Any) -> SupporterOut:
    support, member = row
    return SupporterOut(
        member_id=member.id,
        full_name=member.full_name,
        membership_type=member.membership_type,
        reserve_on_arrival=support.reserve_on_arrival,
        created_at=format_datetime(support.created_at),
    )


def supporters_of(db: Session, suggestion_id: int) -> list[Support]:
    """The supports of a suggestion in support order."""
    return list(
        db.scalars(
            sa.select(Support).where(Support.suggestion_id == suggestion_id).order_by(Support.created_at, Support.id)
        )
    )
