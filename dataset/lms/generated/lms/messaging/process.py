"""Scheduled processing: scheduled announcements that became live and answered threads that went inactive."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.messaging.announcements import release_due
from lms.messaging.events import record_event
from lms.messaging.models import CLOSE_INACTIVE, THREAD_ANSWERED, Message, Thread
from lms.messaging.rules import INACTIVE_DAYS
from lms.messaging.schemas import ProcessOut
from lms.messaging.usage import close_thread


def close_inactive(db: Session, now: datetime.datetime, actor: User) -> int:
    """Close the ``answered`` threads whose last message is more than ``INACTIVE_DAYS`` days old.

    Gives the number of closed threads."""
    limit = datetime.timedelta(days=INACTIVE_DAYS)
    inactive = db.scalars(
        sa.select(Thread)
        .join(Message, Message.thread_id == Thread.id)
        .where(Thread.status == THREAD_ANSWERED)
        .group_by(Thread.id)
        .having(sa.func.max(Message.created_at) < now - limit)
        .order_by(Thread.id)
    ).all()
    for thread in inactive:
        close_thread(db, now, actor.id, thread, CLOSE_INACTIVE)
    return len(inactive)


def process(db: Session, now: datetime.datetime, actor: User) -> ProcessOut:
    released = release_due(db, now)
    closed = close_inactive(db, now, actor)
    result = ProcessOut(announcements_released=released, threads_closed=closed)
    record_event(db, now, actor.id, "messaging_processed", "messaging", None, result.model_dump())
    return result
