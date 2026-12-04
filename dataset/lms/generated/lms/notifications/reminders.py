"""Daily reminders (LIB-NOT-05, LIB-NOT-06): ``due_reminder`` and ``overdue_notice``."""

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
from lms.notifications.records import create_notification, notification_exists
from lms.notifications.system_notices import title_of_loan


def _open_loans(db: Session, *conditions: sa.ColumnElement[bool]) -> list[Loan]:
    stmt = sa.select(Loan).where(Loan.status == "open", *conditions).order_by(Loan.id)
    return list(db.scalars(stmt).all())


def _already_sent(db: Session, type_: str, loan_id: int, reminder_date: datetime.date) -> bool:
    return notification_exists(
        db, type_, Notification.loan_id == loan_id, Notification.reminder_date == reminder_date
    )


def _send_due_reminders(db: Session, now: datetime.datetime, next_day: datetime.date) -> int:
    count = 0
    for loan in _open_loans(db, Loan.due_date == next_day):
        if _already_sent(db, "due_reminder", loan.id, loan.due_date):
            continue
        title = title_of_loan(db, loan)
        create_notification(
            db, now, loan.member_id, "due_reminder",
            f'Your loan of "{title}" is due on {loan.due_date.isoformat()}.',
            loan_id=loan.id, reminder_date=loan.due_date,
        )
        count += 1
    return count


def _send_overdue_notices(db: Session, now: datetime.datetime, today: datetime.date) -> int:
    count = 0
    for loan in _open_loans(db, Loan.due_date < today):
        if _already_sent(db, "overdue_notice", loan.id, today):
            continue
        title = title_of_loan(db, loan)
        create_notification(
            db, now, loan.member_id, "overdue_notice",
            f'Your loan of "{title}" was due on {loan.due_date.isoformat()} and is overdue.',
            loan_id=loan.id, reminder_date=today,
        )
        count += 1
    return count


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
