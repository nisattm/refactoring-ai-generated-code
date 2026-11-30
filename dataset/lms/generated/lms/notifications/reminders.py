"""Daily reminders (LIB-NOT-05, LIB-NOT-06)."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.core.calendar import add_working_days
from lms.loans.models import Loan
from lms.notifications import messages
from lms.notifications.models import Notification
from lms.notifications.records import create_notification, title_of_loan


def _already_sent(db: Session, type_: str, loan_id: int, reminder_date: datetime.date) -> bool:
    stmt = sa.select(Notification.id).where(
        Notification.type == type_, Notification.loan_id == loan_id, Notification.reminder_date == reminder_date
    )
    return db.scalar(stmt.limit(1)) is not None


def _open_loans(db: Session, *conditions: sa.ColumnElement[bool]) -> list[Loan]:
    stmt = sa.select(Loan).where(Loan.status == "open", *conditions).order_by(Loan.id)
    return list(db.scalars(stmt).all())


def _send_once(
    db: Session,
    now: datetime.datetime,
    loan: Loan,
    type_: str,
    reminder_date: datetime.date,
    message_for: Callable[[str, datetime.date], str],
) -> bool:
    """Create the reminder unless one of this type was already sent for the date; True if created."""
    if _already_sent(db, type_, loan.id, reminder_date):
        return False
    message = message_for(title_of_loan(db, loan), loan.due_date)
    create_notification(
        db, now, loan.member_id, type_, message, loan_id=loan.id, reminder_date=reminder_date
    )
    return True


def run_reminders(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]
) -> tuple[int, int]:
    """Create today's ``due_reminder`` and ``overdue_notice`` notifications; returns the two counts."""
    today = now.date()
    next_day = add_working_days(today, 1, holidays)

    due_reminders = sum(
        _send_once(db, now, loan, "due_reminder", loan.due_date, messages.due_reminder_message)
        for loan in _open_loans(db, Loan.due_date == next_day)
    )
    overdue_notices = sum(
        _send_once(db, now, loan, "overdue_notice", today, messages.overdue_notice_message)
        for loan in _open_loans(db, Loan.due_date < today)
    )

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
