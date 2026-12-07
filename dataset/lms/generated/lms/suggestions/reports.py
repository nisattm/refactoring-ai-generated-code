"""Suggestions report (LIB-SUG-44)."""

from __future__ import annotations

import datetime
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal
from typing import get_args

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.suggestions import rules
from lms.suggestions.models import (
    APPROVED_OR_LATER,
    AVAILABLE,
    EXPIRED,
    MERGED,
    ORDERED,
    REJECTED,
    WITHDRAWN,
    Suggestion,
)
from lms.suggestions.schemas import RejectedCountsOut, RejectReason, SuggestionReportOut, TopOut
from lms.suggestions.service import stats

TOP = 5


def _average_days(suggestions: list[Suggestion]) -> str | None:
    """The mean number of days from submission to availability, to one decimal place."""
    days = [(s.available_at.date() - s.submitted_at.date()).days for s in suggestions if s.available_at is not None]
    if not days:
        return None
    mean = (Decimal(sum(days)) / Decimal(len(days))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return format(mean, "f")


def suggestion_report(
    db: Session, first: datetime.date, last: datetime.date, branch_id: int | None
) -> SuggestionReportOut:
    start, end = rules.day_range_bounds(first, last)
    stmt = sa.select(Suggestion).where(Suggestion.submitted_at >= start, Suggestion.submitted_at < end)
    if branch_id is not None:
        stmt = stmt.where(Suggestion.branch_id == branch_id)
    suggestions = list(db.scalars(stmt.order_by(Suggestion.id)))

    by_status = Counter(s.status for s in suggestions)
    reasons = Counter(s.reject_reason for s in suggestions if s.status == REJECTED)
    rejected = RejectedCountsOut(**{reason: reasons[reason] for reason in get_args(RejectReason)})
    figures = stats(db, suggestions)
    ranked = sorted(suggestions, key=lambda s: (-figures[s.id][0], s.submitted_at, s.id))[:TOP]
    return SuggestionReportOut(
        submitted=len(suggestions),
        approved=sum(by_status[status] for status in APPROVED_OR_LATER),
        rejected=rejected,
        ordered=by_status[ORDERED],
        available=by_status[AVAILABLE],
        withdrawn=by_status[WITHDRAWN],
        merged=by_status[MERGED],
        expired=by_status[EXPIRED],
        average_days_to_available=_average_days(suggestions),
        top=[TopOut(suggestion_id=s.id, title=s.title, score=figures[s.id][0]) for s in ranked],
    )
