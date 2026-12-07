"""Scheduled announcements and inactive threads (LIB-MSG-07, LIB-MSG-28, LIB-MSG-42)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.messaging.announcements import release_due
from lms.messaging.common import audit
from lms.messaging.models import ANSWERED, CLOSE_INACTIVE, Message, Thread
from lms.messaging.rules import INACTIVE_DAYS
from lms.messaging.schemas import ProcessOut
from lms.messaging.usage import close_thread


def close_inactive(db: Session, now: datetime.datetime, actor: User) -> int:
    """LIB-MSG-28: ``answered`` threads whose last message is more than 14 days old."""
    limit = datetime.timedelta(days=INACTIVE_DAYS)
    last_message = (
        sa.select(Message.thread_id, sa.func.max(Message.created_at).label("last_at"))
        .group_by(Message.thread_id)
        .subquery()
    )
    answered = db.execute(
        sa.select(Thread, last_message.c.last_at)
        .join(last_message, last_message.c.thread_id == Thread.id)
        .where(Thread.status == ANSWERED)
        .order_by(Thread.id)
    ).all()
    closed = 0
    for thread, last_at in answered:
        if last_at is not None and now - last_at > limit:
            close_thread(db, now, actor.id, thread, CLOSE_INACTIVE)
            closed += 1
    return closed


def process(db: Session, now: datetime.datetime, actor: User) -> ProcessOut:
    released = release_due(db, now)
    closed = close_inactive(db, now, actor)
    result = ProcessOut(announcements_released=released, threads_closed=closed)
    audit(db, now, actor.id, "messaging_processed", "messaging", None, result.model_dump())
    return result
