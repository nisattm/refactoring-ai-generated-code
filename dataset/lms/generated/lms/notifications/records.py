"""Storage primitives shared by the notification files: creating a record and asking whether one exists."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.notifications.models import Notification


def create_notification(
    db: Session,
    now: datetime.datetime,
    member_id: int,
    type_: str,
    message: str,
    *,
    reminder_date: datetime.date | None = None,
    **links: int | None,
) -> Notification:
    """Store a notification; ``links`` are the ``*_id`` columns of the entity the notification is about."""
    notification = Notification(
        member_id=member_id,
        type=type_,
        message=message,
        created_at=now,
        reminder_date=reminder_date,
        **links,
    )
    db.add(notification)
    db.flush()
    return notification


def notification_exists(db: Session, type_: str, *conditions: sa.ColumnElement[bool]) -> bool:
    """Whether a notification of this type that also matches all ``conditions`` was already created."""
    stmt = sa.select(Notification.id).where(Notification.type == type_, *conditions)
    return db.scalar(stmt.limit(1)) is not None
