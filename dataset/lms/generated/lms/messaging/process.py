"""Processing that runs on request: release scheduled announcements and close inactive threads."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.messaging.announcements import release_due
from lms.messaging.models import CLOSE_INACTIVE, THREAD_ANSWERED, Message, Thread
from lms.messaging.rules import INACTIVE_DAYS
from lms.messaging.schemas import MessagingProcessOut
from lms.messaging.support import record_event
from lms.messaging.usage import close_thread


def close_inactive(db: Session, now: datetime.datetime, actor: User) -> int:
    """Close the ``answered`` threads whose last message is more than ``INACTIVE_DAYS`` days old."""
    cutoff = now - datetime.timedelta(days=INACTIVE_DAYS)
    inactive = (
        sa.select(Message.thread_id)
        .group_by(Message.thread_id)
        .having(sa.func.max(Message.created_at) < cutoff)
    )
    threads = db.scalars(
        sa.select(Thread).where(Thread.status == THREAD_ANSWERED, Thread.id.in_(inactive)).order_by(Thread.id)
    ).all()
    for thread in threads:
        close_thread(db, now, actor.id, thread, CLOSE_INACTIVE)
    return len(threads)


def process(db: Session, now: datetime.datetime, actor: User) -> MessagingProcessOut:
    released = release_due(db, now)
    closed = close_inactive(db, now, actor)
    result = MessagingProcessOut(announcements_released=released, threads_closed=closed)
    record_event(db, now, actor.id, "messaging_processed", "messaging", None, result.model_dump())
    return result
