"""Messaging report (LIB-MSG-39)."""

from __future__ import annotations

import datetime
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.clock import LOCAL_TZ
from lms.messaging.models import CATEGORIES, CLOSED, IMPORTANT, OPEN, Announcement, ReadMark, Thread
from lms.messaging.schemas import AnnouncementsReportOut, ByCategoryOut, MessagingReportOut


def _mean(values: list[Decimal]) -> str | None:
    if not values:
        return None
    mean = (sum(values, Decimal(0)) / Decimal(len(values))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return format(mean, "f")


def _bounds(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The local start of ``first`` and the local start of the day after ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def _thread_figures(threads: list[Thread], now: datetime.datetime) -> dict[str, Any]:
    """The fields of the report that come from the threads."""
    categories = Counter(t.category for t in threads)
    replied = [t for t in threads if t.first_reply_at is not None]
    hours = [Decimal((t.first_reply_at - t.created_at).total_seconds()) / Decimal(3600) for t in replied]
    ratings = [Decimal(t.rating) for t in threads if t.rating is not None]
    return {
        "threads": len(threads),
        "by_category": ByCategoryOut(**{c: categories[c] for c in CATEGORIES}),
        "answered": len(replied),
        "average_first_reply_hours": _mean(hours),
        "overdue_now": sum(1 for t in threads if t.status == OPEN and t.due_at is not None and now > t.due_at),
        "closed": sum(1 for t in threads if t.status == CLOSED),
        "average_rating": _mean(ratings),
    }


def _announcement_figures(db: Session, rows: list[Any]) -> AnnouncementsReportOut:
    """The figures of the published announcements; ``rows`` hold ``(id, priority)``."""
    reads = 0
    if rows:
        reads = (
            db.scalar(
                sa.select(sa.func.count())
                .select_from(ReadMark)
                .where(ReadMark.announcement_id.in_([a_id for a_id, _ in rows]))
            )
            or 0
        )
    return AnnouncementsReportOut(
        published=len(rows),
        important=sum(1 for _, priority in rows if priority == IMPORTANT),
        reads=reads,
    )


def messaging_report(
    db: Session, now: datetime.datetime, first: datetime.date, last: datetime.date, branch_id: int | None
) -> MessagingReportOut:
    start, end = _bounds(first, last)
    threads_stmt = sa.select(Thread).where(Thread.created_at >= start, Thread.created_at < end)
    announcements_stmt = sa.select(Announcement.id, Announcement.priority).where(
        Announcement.published_at >= start, Announcement.published_at < end
    )
    if branch_id is not None:
        threads_stmt = threads_stmt.where(Thread.branch_id == branch_id)
        announcements_stmt = announcements_stmt.where(Announcement.branch_id == branch_id)
    threads = list(db.scalars(threads_stmt.order_by(Thread.id)))
    rows = list(db.execute(announcements_stmt).all())
    return MessagingReportOut(
        **_thread_figures(threads, now),
        announcements=_announcement_figures(db, rows),
    )
