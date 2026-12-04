"""Reading suggestions: the score, the list and the output forms for members and staff."""

from __future__ import annotations

import dataclasses
from collections import defaultdict
from typing import Any, NamedTuple, overload

import sqlalchemy as sa
from sqlalchemy.orm import InstrumentedAttribute, Session

from lms.catalog.isbn import normalize_isbn
from lms.core.errors import ValidationFailed
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.core.timeutil import format_datetime
from lms.members.models import Member
from lms.suggestions import rules
from lms.suggestions.common import filter_equal, format_optional_datetime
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

# --- score ----------------------------------------------------------------------------------


@overload
def weight_of(membership_type: str) -> int: ...


@overload
def weight_of(membership_type: InstrumentedAttribute[str]) -> sa.ColumnElement[int]: ...


def weight_of(membership_type: str | InstrumentedAttribute[str]) -> int | sa.ColumnElement[int]:
    """The weight of a member in a score, from ``rules.WEIGHTS``: a number for a membership type given as text, an
    SQL expression for a membership type given as a column."""
    if isinstance(membership_type, str):
        return rules.WEIGHTS.get(membership_type, 0)
    return sa.case(rules.WEIGHTS, value=membership_type, else_=0)


def score_expr() -> sa.ColumnElement[int]:
    """The score of a suggestion as an SQL expression.

    The score exists in two forms: this one is for ordering the list, where the database has to sort all
    suggestions by score before a page is cut; ``stats`` computes the same score in Python for the suggestions of
    one page that are about to be output (together with the number of supporters)."""
    owner = (
        sa.select(weight_of(Member.membership_type))
        .where(Member.id == Suggestion.member_id)
        .correlate(Suggestion)
        .scalar_subquery()
    )
    supporters = (
        sa.select(sa.func.coalesce(sa.func.sum(weight_of(Member.membership_type)), 0))
        .select_from(Support)
        .join(Member, Member.id == Support.member_id)
        .where(Support.suggestion_id == Suggestion.id)
        .correlate(Suggestion)
        .scalar_subquery()
    )
    return sa.func.coalesce(owner, 0) + supporters


class Figures(NamedTuple):
    """The score of a suggestion and its number of supporters; indexing as a pair works too."""

    score: int
    supporters: int


def stats(db: Session, suggestions: list[Suggestion]) -> dict[int, Figures]:
    """``{suggestion_id: Figures}``: the score in Python (see ``score_expr`` for the SQL form)."""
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
        score[s.id] += weight_of(type_of[s.member_id])
    rows = db.execute(
        sa.select(Support.suggestion_id, Member.membership_type)
        .join(Member, Member.id == Support.member_id)
        .where(Support.suggestion_id.in_(ids))
    )
    for suggestion_id, membership_type in rows:
        score[suggestion_id] += weight_of(membership_type)
        count[suggestion_id] += 1
    return {i: Figures(score[i], count[i]) for i in ids}


# --- output ---------------------------------------------------------------------------------

_FORMATTED_OR_COMPUTED = {
    "member_id",
    "estimated_price",
    "submitted_at",
    "reviewed_at",
    "ordered_at",
    "available_at",
    "score",
    "supporters",
    "mine",
    "supported_by_me",
}
# The fields of the output that are copied from the suggestion as they are.
_COPIED_FIELDS = tuple(name for name in SuggestionOut.model_fields if name not in _FORMATTED_OR_COMPUTED)


def _viewer_fields(s: Suggestion, viewer: Viewer, supported: set[int]) -> dict[str, Any]:
    """The fields that depend on who reads: staff see the member; a member sees the member of their own suggestions
    (unless hidden) and ``mine`` and ``supported_by_me``."""
    if viewer.is_staff:
        return {"member_id": s.member_id}
    mine = s.member_id == viewer.member_id
    fields: dict[str, Any] = {"mine": mine, "supported_by_me": s.id in supported}
    if mine and not viewer.hide_member_id:
        fields["member_id"] = s.member_id
    return fields


def _supported_ids(db: Session, suggestions: list[Suggestion], viewer: Viewer) -> set[int]:
    """The ids of the suggestions the (member) viewer supports."""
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
        fields: dict[str, Any] = {name: getattr(s, name) for name in _COPIED_FIELDS}
        fields |= {
            "estimated_price": format_amount(s.estimated_price) if s.estimated_price is not None else None,
            "submitted_at": format_datetime(s.submitted_at),
            "reviewed_at": format_optional_datetime(s.reviewed_at),
            "ordered_at": format_optional_datetime(s.ordered_at),
            "available_at": format_optional_datetime(s.available_at),
            "score": figures[s.id].score,
            "supporters": figures[s.id].supporters,
        }
        fields |= _viewer_fields(s, viewer, supported)
        outs.append(SuggestionOut.model_validate(fields))
    return outs


def to_out(db: Session, suggestion: Suggestion, viewer: Viewer) -> SuggestionOut:
    return to_outs(db, [suggestion], viewer)[0]


# --- lists ----------------------------------------------------------------------------------


def _text_filter(needle: str) -> sa.ColumnElement[bool]:
    """The title or the author contains ``needle`` (already normalized)."""
    return sa.or_(
        sa.func.lms_normalize(Suggestion.title).contains(needle, autoescape=True),
        sa.func.lms_normalize(Suggestion.author_text).contains(needle, autoescape=True),
    )


def _parse_isbn(isbn: str) -> str:
    """The normalized ISBN of a query parameter; a wrong one is a ``422``."""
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
    """The suggestions the viewer may see, best score first: members see open suggestions only, and only staff can
    filter by member."""
    stmt = sa.select(Suggestion).order_by(score_expr().desc(), Suggestion.submitted_at, Suggestion.id)
    if viewer.is_staff:
        stmt = filter_equal(stmt, Suggestion.member_id, member_id)
    else:
        stmt = stmt.where(Suggestion.status.in_(rules.OPEN_STATUSES))
    stmt = filter_equal(stmt, Suggestion.status, status)
    stmt = filter_equal(stmt, Suggestion.branch_id, branch_id)
    needle = normalize(q.strip()) if q is not None else ""
    if needle:
        stmt = stmt.where(_text_filter(needle))
    if isbn is not None:
        stmt = stmt.where(Suggestion.isbn == _parse_isbn(isbn))
    return stmt


def member_suggestions(db: Session, member_id: int, viewer: Viewer) -> tuple[list[SuggestionOut], list[SuggestionOut]]:
    """The suggestions of a member and the open ones the member supports, newest first."""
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


def supporters_stmt(suggestion_id: int) -> sa.Select[tuple[Support, Member]]:
    """The supports of a suggestion with their members, in support order."""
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
