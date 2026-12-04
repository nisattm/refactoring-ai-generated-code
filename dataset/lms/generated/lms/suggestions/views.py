"""Reading suggestions: scores, output models, lists and supporters."""

from __future__ import annotations

import dataclasses
from collections import defaultdict
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.isbn import normalize_isbn
from lms.core.errors import ValidationFailed
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.core.timeutil import format_datetime
from lms.members.models import Member
from lms.suggestions import rules
from lms.suggestions.common import format_optional_datetime, where_equals
from lms.suggestions.models import Suggestion, Support
from lms.suggestions.schemas import SuggestionOut, SupporterOut


@dataclasses.dataclass(frozen=True)
class Viewer:
    """Who reads suggestions: staff see everything; a member sees ``mine`` and ``supported_by_me`` and no
    ``member_id`` of other members' suggestions."""

    member_id: int | None = None  # None for staff
    hide_member_id: bool = False

    @property
    def is_staff(self) -> bool:
        return self.member_id is None


STAFF = Viewer()


class Figures(NamedTuple):
    """Score and number of supporters of one suggestion."""

    score: int
    supporters: int


# --- score ----------------------------------------------------------------------------------
#
# The score of a suggestion is the sum of the weights (``rules.WEIGHTS``) of its owner and its supporters. It exists
# in two forms because it is needed in two places: ``score_expr`` is the SQL form, so that lists can be ordered by
# it in the database before they are paginated, and ``stats`` is the Python form for the output of the suggestions
# that are already loaded. Both take the weights from ``rules``.


def _weight_case() -> sa.ColumnElement[int]:
    return sa.case(rules.WEIGHTS, value=Member.membership_type, else_=0)


def score_expr() -> sa.ColumnElement[int]:
    """The score of a suggestion as an SQL expression, for ordering."""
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


def stats(db: Session, suggestions: list[Suggestion]) -> dict[int, Figures]:
    """The score and the number of supporters of each suggestion, by suggestion id."""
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
        score[s.id] += rules.weight_of(type_of[s.member_id])
    rows = db.execute(
        sa.select(Support.suggestion_id, Member.membership_type)
        .join(Member, Member.id == Support.member_id)
        .where(Support.suggestion_id.in_(ids))
    )
    for suggestion_id, membership_type in rows:
        score[suggestion_id] += rules.weight_of(membership_type)
        count[suggestion_id] += 1
    return {i: Figures(score[i], count[i]) for i in ids}


# --- output ---------------------------------------------------------------------------------

_TIME_FIELDS = ("submitted_at", "reviewed_at", "ordered_at", "available_at")
# The fields of the output that are copied from the suggestion as they are. The others are formatted, computed or
# depend on the viewer.
_COPIED_FIELDS = tuple(
    name
    for name in SuggestionOut.model_fields
    if name in Suggestion.__table__.columns and name not in {"member_id", "estimated_price", *_TIME_FIELDS}
)


def _viewer_fields(s: Suggestion, viewer: Viewer, supported: set[int]) -> dict[str, Any]:
    """The fields that depend on the viewer; fields a reader must not see are left out."""
    if viewer.is_staff:
        return {"member_id": s.member_id}
    mine = s.member_id == viewer.member_id
    fields: dict[str, Any] = {"mine": mine, "supported_by_me": s.id in supported}
    if mine and not viewer.hide_member_id:
        fields["member_id"] = s.member_id
    return fields


def _supported_ids(db: Session, suggestions: list[Suggestion], viewer: Viewer) -> set[int]:
    """The ids of the suggestions the viewer supports (none for staff)."""
    if viewer.is_staff or not suggestions:
        return set()
    return set(
        db.scalars(
            sa.select(Support.suggestion_id).where(
                Support.member_id == viewer.member_id, Support.suggestion_id.in_([s.id for s in suggestions])
            )
        )
    )


def _to_out(s: Suggestion, figures: Figures, viewer: Viewer, supported: set[int]) -> SuggestionOut:
    source: dict[str, Any] = {name: getattr(s, name) for name in _COPIED_FIELDS}
    source["estimated_price"] = None if s.estimated_price is None else format_amount(s.estimated_price)
    source["submitted_at"] = format_datetime(s.submitted_at)
    for name in _TIME_FIELDS[1:]:
        source[name] = format_optional_datetime(getattr(s, name))
    source.update(score=figures.score, supporters=figures.supporters)
    return SuggestionOut(**source, **_viewer_fields(s, viewer, supported))


def to_outs(db: Session, suggestions: list[Suggestion], viewer: Viewer) -> list[SuggestionOut]:
    figures = stats(db, suggestions)
    supported = _supported_ids(db, suggestions, viewer)
    return [_to_out(s, figures[s.id], viewer, supported) for s in suggestions]


def to_out(db: Session, suggestion: Suggestion, viewer: Viewer) -> SuggestionOut:
    return to_outs(db, [suggestion], viewer)[0]


# --- lists ----------------------------------------------------------------------------------


def _text_filter(needle: str) -> sa.ColumnElement[bool]:
    """Title or author contains ``needle`` (already normalized)."""
    return sa.or_(
        sa.func.lms_normalize(Suggestion.title).contains(needle, autoescape=True),
        sa.func.lms_normalize(Suggestion.author_text).contains(needle, autoescape=True),
    )


def _parse_isbn(isbn: str) -> str:
    try:
        return normalize_isbn(isbn.strip())
    except ValueError as exc:
        raise ValidationFailed.single("isbn", str(exc)) from None


def list_stmt(
    viewer: Viewer,
    *,
    status: str | None,
    branch_id: int | None,
    member_id: int | None,
    q: str | None,
    isbn: str | None,
) -> sa.Select[tuple[Suggestion]]:
    """Suggestions, highest score first. Members see open suggestions only."""
    stmt = sa.select(Suggestion).order_by(score_expr().desc(), Suggestion.submitted_at, Suggestion.id)
    if not viewer.is_staff:
        stmt = stmt.where(Suggestion.status.in_(rules.OPEN_STATUSES))
    else:
        stmt = where_equals(stmt, Suggestion.member_id, member_id)
    stmt = where_equals(stmt, Suggestion.status, status)
    stmt = where_equals(stmt, Suggestion.branch_id, branch_id)
    needle = normalize(q.strip()) if q is not None else ""
    if needle:
        stmt = stmt.where(_text_filter(needle))
    if isbn is not None:
        stmt = stmt.where(Suggestion.isbn == _parse_isbn(isbn))
    return stmt


def member_suggestions(db: Session, member_id: int, viewer: Viewer) -> tuple[list[SuggestionOut], list[SuggestionOut]]:
    """The suggestions of a member and the open suggestions the member supports."""
    own = list(
        db.scalars(sa.select(Suggestion).where(Suggestion.member_id == member_id).order_by(Suggestion.id.desc()))
    )
    supported = list(
        db.scalars(
            sa.select(Suggestion)
            .join(Support, Support.suggestion_id == Suggestion.id)
            .where(Support.member_id == member_id, Suggestion.status.in_(rules.OPEN_STATUSES))
            .order_by(Suggestion.id.desc())
        )
    )
    return to_outs(db, own, viewer), to_outs(db, supported, viewer)


# --- supporters -----------------------------------------------------------------------------


def supporters_stmt(suggestion_id: int) -> sa.Select[tuple[Support, Member]]:
    return (
        sa.select(Support, Member)
        .join(Member, Member.id == Support.member_id)
        .where(Support.suggestion_id == suggestion_id)
        .order_by(Support.created_at, Support.member_id)
    )


def supporter_out(row: sa.Row[tuple[Support, Member]]) -> SupporterOut:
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
