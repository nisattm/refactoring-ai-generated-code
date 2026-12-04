"""Suggestions report."""

from __future__ import annotations

import datetime
from collections import Counter
from collections.abc import Collection
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.suggestions import rules
from lms.suggestions.common import filter_equal
from lms.suggestions.models import Suggestion
from lms.suggestions.schemas import RejectedCountsOut, SuggestionReportOut, TopOut
from lms.suggestions.service import Figures, stats


def _suggestions_in_range(
    db: Session, first: datetime.date, last: datetime.date, branch_id: int | None
) -> list[Suggestion]:
    """The suggestions submitted on the local days ``first`` to ``last`` (of the branch, if given), by id."""
    start, end = rules.local_day_range(first, last)
    stmt = sa.select(Suggestion).where(Suggestion.submitted_at >= start, Suggestion.submitted_at < end)
    stmt = filter_equal(stmt, Suggestion.branch_id, branch_id)
    return list(db.scalars(stmt.order_by(Suggestion.id)))


def _count(suggestions: list[Suggestion], statuses: Collection[str]) -> int:
    return sum(1 for s in suggestions if s.status in statuses)


def _rejected_counts(suggestions: list[Suggestion]) -> RejectedCountsOut:
    """The rejected suggestions for each reject reason."""
    reasons = Counter(s.reject_reason for s in suggestions if s.status == rules.REJECTED)
    return RejectedCountsOut(**{reason: reasons[reason] for reason in rules.REJECT_REASONS})


def _average_days(suggestions: list[Suggestion]) -> str | None:
    """Mean days from submission to availability (one decimal, halves rounded up), ``None`` if none is available."""
    days = [(s.available_at.date() - s.submitted_at.date()).days for s in suggestions if s.available_at is not None]
    if not days:
        return None
    mean = (Decimal(sum(days)) / Decimal(len(days))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return format(mean, "f")


def _top(suggestions: list[Suggestion], figures: dict[int, Figures]) -> list[TopOut]:
    """The best scored suggestions; equal scores: the earlier submitted first."""
    ranked = sorted(suggestions, key=lambda s: (-figures[s.id].score, s.submitted_at, s.id))[: rules.REPORT_TOP]
    return [TopOut(suggestion_id=s.id, title=s.title, score=figures[s.id].score) for s in ranked]


def suggestion_report(
    db: Session, first: datetime.date, last: datetime.date, branch_id: int | None
) -> SuggestionReportOut:
    suggestions = _suggestions_in_range(db, first, last, branch_id)
    return SuggestionReportOut(
        submitted=len(suggestions),
        approved=_count(suggestions, rules.APPROVED_OR_LATER),
        rejected=_rejected_counts(suggestions),
        ordered=_count(suggestions, [rules.ORDERED]),
        available=_count(suggestions, [rules.AVAILABLE]),
        withdrawn=_count(suggestions, [rules.WITHDRAWN]),
        merged=_count(suggestions, [rules.MERGED]),
        expired=_count(suggestions, [rules.EXPIRED]),
        average_days_to_available=_average_days(suggestions),
        top=_top(suggestions, stats(db, suggestions)),
    )
