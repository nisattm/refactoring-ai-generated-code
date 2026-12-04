"""Messaging report: threads and announcements of a period."""

from __future__ import annotations

import datetime
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.clock import LOCAL_TZ
from lms.messaging.common import one_decimal
from lms.messaging.models import CATEGORIES, PRIORITY_IMPORTANT, THREAD_CLOSED, Announcement, ReadMark, Thread
from lms.messaging.schemas import AnnouncementsReportOut, ByCategoryOut, MessagingReportOut
from lms.messaging.support import count


def _mean(values: Sequence[Decimal]) -> str | None:
    if not values:
        return None
    return one_decimal(sum(values, Decimal(0)) / Decimal(len(values)))


def _window(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The local date-times from the start of ``first`` up to (not including) the start of the day after ``last``."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def _thread_figures(threads: Sequence[Thread], now: datetime.datetime) -> dict[str, Any]:
    """The thread part of the report: counts, mean first reply time in hours and mean rating."""
    replied = [t for t in threads if t.first_reply_at is not None]
    hours = [Decimal((t.first_reply_at - t.created_at).total_seconds()) / Decimal(3600) for t in replied]
    ratings = [Decimal(t.rating) for t in threads if t.rating is not None]
    categories = Counter(t.category for t in threads)
    return {
        "threads": len(threads),
        "by_category": ByCategoryOut(**{c: categories[c] for c in CATEGORIES}),
        "answered": len(replied),
        "average_first_reply_hours": _mean(hours),
        "overdue_now": sum(1 for t in threads if t.is_overdue(now)),
        "closed": sum(1 for t in threads if t.status == THREAD_CLOSED),
        "average_rating": _mean(ratings),
    }


def _announcement_figures(db: Session, announcements: Sequence[Any]) -> AnnouncementsReportOut:
    """The announcement part of the report; ``announcements`` are rows of ``(id, priority)``."""
    reads = 0
    if announcements:
        reads = count(
            db,
            sa.select(sa.func.count())
            .select_from(ReadMark)
            .where(ReadMark.announcement_id.in_([a_id for a_id, _ in announcements])),
        )
    return AnnouncementsReportOut(
        published=len(announcements),
        important=sum(1 for _, priority in announcements if priority == PRIORITY_IMPORTANT),
        reads=reads,
    )


def messaging_report(
    db: Session, now: datetime.datetime, first: datetime.date, last: datetime.date, branch_id: int | None
) -> MessagingReportOut:
    start, end = _window(first, last)
    threads_stmt = sa.select(Thread).where(Thread.created_at >= start, Thread.created_at < end)
    announcements_stmt = sa.select(Announcement.id, Announcement.priority).where(
        Announcement.published_at >= start, Announcement.published_at < end
    )
    if branch_id is not None:
        threads_stmt = threads_stmt.where(Thread.branch_id == branch_id)
        announcements_stmt = announcements_stmt.where(Announcement.branch_id == branch_id)
    # The threads are loaded and counted in Python: the mean first reply time needs the time differences, and the mean
    # rating must be rounded from an exact Decimal, which an SQL average (a float) would not give for all values.
    threads = list(db.scalars(threads_stmt.order_by(Thread.id)))
    announcements = db.execute(announcements_stmt).all()
    return MessagingReportOut(**_thread_figures(threads, now), announcements=_announcement_figures(db, announcements))
