"""Due reminders and overdue notices (LIB-NOT-05, LIB-NOT-06)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.core.calendar import add_working_days
from lms.loans.models import Loan
from lms.notifications.models import Notification
from lms.notifications.records import create_notification, loan_title, notification_exists


def _already_sent(db: Session, type_: str, loan_id: int, reminder_date: datetime.date) -> bool:
    return notification_exists(
        db,
        Notification.type == type_,
        Notification.loan_id == loan_id,
        Notification.reminder_date == reminder_date,
    )


def _open_loans(db: Session, *conditions: sa.ColumnElement[bool]) -> list[Loan]:
    return list(db.scalars(sa.select(Loan).where(Loan.status == "open", *conditions).order_by(Loan.id)).all())


def _send_due_reminders(db: Session, now: datetime.datetime, next_day: datetime.date) -> int:
    sent = 0
    for loan in _open_loans(db, Loan.due_date == next_day):
        if _already_sent(db, "due_reminder", loan.id, loan.due_date):
            continue
        message = f'Your loan of "{loan_title(db, loan)}" is due on {loan.due_date.isoformat()}.'
        create_notification(
            db, now, loan.member_id, "due_reminder", message, loan_id=loan.id, reminder_date=loan.due_date
        )
        sent += 1
    return sent


def _send_overdue_notices(db: Session, now: datetime.datetime, today: datetime.date) -> int:
    sent = 0
    for loan in _open_loans(db, Loan.due_date < today):
        if _already_sent(db, "overdue_notice", loan.id, today):
            continue
        message = f'Your loan of "{loan_title(db, loan)}" was due on {loan.due_date.isoformat()} and is overdue.'
        create_notification(db, now, loan.member_id, "overdue_notice", message, loan_id=loan.id, reminder_date=today)
        sent += 1
    return sent


def run_reminders(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]
) -> tuple[int, int]:
    """Create today's ``due_reminder`` and ``overdue_notice`` notifications; returns the two counts."""
    today = now.date()
    due_reminders = _send_due_reminders(db, now, add_working_days(today, 1, holidays))
    overdue_notices = _send_overdue_notices(db, now, today)

    record(
        db,
        at=now,
        event="reminders_run",
        actor_user_id=actor.id,
        entity_type="notification",
        entity_id=None,
        details={"due_reminders": due_reminders, "overdue_notices": overdue_notices},
    )
    return due_reminders, overdue_notices
