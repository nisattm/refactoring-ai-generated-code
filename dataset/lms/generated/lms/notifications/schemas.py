"""Response schemas of module 8 (section 14)."""

from __future__ import annotations

import datetime

from pydantic import BaseModel

from lms.core.timeutil import format_datetime
from lms.notifications.models import Notification
from lms.notifications.notification_types import NotificationType

__all__ = [
    "NotificationOut",
    "NotificationType",
    "ReadAllOut",
    "RemindersOut",
    "UnreadCountOut",
    "notification_out",
]


class NotificationOut(BaseModel):
    id: int
    member_id: int
    type: str
    message: str
    loan_id: int | None
    reservation_id: int | None
    fee_id: int | None
    created_at: str
    read_at: str | None


class UnreadCountOut(BaseModel):
    unread: int


class ReadAllOut(BaseModel):
    updated: int


class RemindersOut(BaseModel):
    due_reminders: int
    overdue_notices: int


def _format_optional_datetime(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def notification_out(n: Notification) -> NotificationOut:
    return NotificationOut(
        id=n.id,
        member_id=n.member_id,
        type=n.type,
        message=n.message,
        loan_id=n.loan_id,
        reservation_id=n.reservation_id,
        fee_id=n.fee_id,
        created_at=format_datetime(n.created_at),
        read_at=_format_optional_datetime(n.read_at),
    )
