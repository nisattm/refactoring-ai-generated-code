"""Reading suggestions: who sees what, scores, listing and the supporters of a suggestion."""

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


class Figures(NamedTuple):
    """The score of a suggestion and the number of its supporters."""

    score: int
    supporters: int


# --- score ----------------------------------------------------------------------------------
# The score of a suggestion (the weight of its owner plus the weights of its supporters) exists in two forms: as
# SQL (``score_expr``), so that the database can order a listing by it, and in Python (``stats``), for the output
# of a page that is already loaded. Both take the weights from ``rules.WEIGHTS``.


def weight_of(membership_type: str) -> int:
    """The weight of a member in a score, in Python."""
    return rules.WEIGHTS.get(membership_type, 0)


def _weight_case() -> Any:
    """The weight of a member in a score, as an SQL expression."""
    return sa.case(rules.WEIGHTS, value=Member.membership_type, else_=0)


def score_expr() -> Any:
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
    """The score and the number of supporters of each suggestion, by suggestion id (the Python form of the score)."""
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

_FORMATTED_FIELDS = ("estimated_price", "submitted_at", "reviewed_at", "ordered_at", "available_at")
_VIEWER_FIELDS = ("member_id", "mine", "supported_by_me", "score", "supporters")
# The fields of the output that are copied from the suggestion as they are.
_COPIED_FIELDS = tuple(
    name for name in SuggestionOut.model_fields if name not in _FORMATTED_FIELDS and name not in _VIEWER_FIELDS
)


def _formatted_fields(s: Suggestion) -> dict[str, Any]:
    return {
        "estimated_price": format_amount(s.estimated_price) if s.estimated_price is not None else None,
        "submitted_at": format_datetime(s.submitted_at),
        "reviewed_at": format_optional_datetime(s.reviewed_at),
        "ordered_at": format_optional_datetime(s.ordered_at),
        "available_at": format_optional_datetime(s.available_at),
    }


def _viewer_fields(s: Suggestion, viewer: Viewer, supported: set[int]) -> dict[str, Any]:
    """The fields that depend on who reads: staff see ``member_id``; a member sees ``mine`` and
    ``supported_by_me``, and ``member_id`` only of their own suggestions (unless it is hidden)."""
    if viewer.is_staff:
        return {"member_id": s.member_id}
    mine = s.member_id == viewer.member_id
    fields: dict[str, Any] = {"mine": mine, "supported_by_me": s.id in supported}
    if mine and not viewer.hide_member_id:
        fields["member_id"] = s.member_id
    return fields


def to_outs(db: Session, suggestions: list[Suggestion], viewer: Viewer) -> list[SuggestionOut]:
    figures = stats(db, suggestions)
    supported: set[int] = set()
    if not viewer.is_staff and suggestions:
        supported = set(
            db.scalars(
                sa.select(Support.suggestion_id).where(
                    Support.member_id == viewer.member_id, Support.suggestion_id.in_([s.id for s in suggestions])
                )
            )
        )
    outs = []
    for s in suggestions:
        fields = {name: getattr(s, name) for name in _COPIED_FIELDS}
        fields.update(_formatted_fields(s))
        fields.update(_viewer_fields(s, viewer, supported))
        fields.update(score=figures[s.id].score, supporters=figures[s.id].supporters)
        outs.append(SuggestionOut(**fields))
    return outs


def to_out(db: Session, suggestion: Suggestion, viewer: Viewer) -> SuggestionOut:
    return to_outs(db, [suggestion], viewer)[0]


# --- listing --------------------------------------------------------------------------------


def _text_filter(needle: str) -> sa.ColumnElement[bool]:
    """The title or the author contains the (normalized) text."""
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
    """The listing, best score first. A member sees only open suggestions; ``member_id`` is for staff."""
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
