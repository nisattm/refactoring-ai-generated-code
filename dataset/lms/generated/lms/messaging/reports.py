"""Messaging report: threads, replies, ratings and announcements of a period."""

from __future__ import annotations

import datetime
from collections import Counter
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.clock import LOCAL_TZ
from lms.messaging.common import one_decimal
from lms.messaging.models import CATEGORIES, PRIORITY_IMPORTANT, THREAD_CLOSED, Announcement, ReadMark, Thread
from lms.messaging.schemas import AnnouncementsReportOut, ByCategoryOut, MessagingReportOut


def _mean(values: list[Decimal]) -> str | None:
    if not values:
        return None
    return one_decimal(sum(values, Decimal(0)) / Decimal(len(values)))


def _window(first: datetime.date, last: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """The start of the first day and the start of the day after the last day, in local time."""
    start = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ)
    end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return start, end


def _thread_figures(threads: list[Thread], now: datetime.datetime) -> dict[str, Any]:
    """The report fields that come from the threads of the period."""
    by_category = Counter(t.category for t in threads)
    replied = [t for t in threads if t.first_reply_at is not None]
    hours = [Decimal((t.first_reply_at - t.created_at).total_seconds()) / Decimal(3600) for t in replied]
    ratings = [Decimal(t.rating) for t in threads if t.rating is not None]
    return {
        "threads": len(threads),
        "by_category": ByCategoryOut(**{c: by_category[c] for c in CATEGORIES}),
        "answered": len(replied),
        "average_first_reply_hours": _mean(hours),
        "overdue_now": sum(1 for t in threads if t.is_overdue(now)),
        "closed": sum(1 for t in threads if t.status == THREAD_CLOSED),
        "average_rating": _mean(ratings),
    }


def _announcement_figures(db: Session, announcements: list[Any]) -> AnnouncementsReportOut:
    """The published and important announcements (rows of id and priority) and their reads."""
    reads = 0
    if announcements:
        reads = (
            db.scalar(
                sa.select(sa.func.count())
                .select_from(ReadMark)
                .where(ReadMark.announcement_id.in_([a_id for a_id, _ in announcements]))
            )
            or 0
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
    # The threads are loaded and counted in Python on purpose: the mean of the first reply time is a Decimal
    # of seconds divided by 3600 and rounded half up, which an SQL average could round differently.
    threads = list(db.scalars(threads_stmt.order_by(Thread.id)))
    announcements = list(db.execute(announcements_stmt).all())
    return MessagingReportOut(
        **_thread_figures(threads, now), announcements=_announcement_figures(db, announcements)
    )
