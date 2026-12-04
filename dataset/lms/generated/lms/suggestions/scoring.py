"""Score and supporter count of suggestions (LIB-SUG-02, LIB-SUG-12)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.members.models import Member
from lms.suggestions import rules
from lms.suggestions.models import Suggestion, Support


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
