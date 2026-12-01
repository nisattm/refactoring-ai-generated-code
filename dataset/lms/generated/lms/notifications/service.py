"""Business logic of module 8: notifications (LIB-NOT-01 to LIB-NOT-07).

Other modules call the ``notify_*`` functions in the transaction of the event they report.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.catalog.models import Book, Copy
from lms.core.calendar import add_working_days
from lms.core.errors import NotFound
from lms.fines.models import Fee
from lms.loans.models import Loan
from lms.notifications import messages
from lms.notifications.models import Notification
from lms.reservations.models import Reservation

DUE_REMINDER = "due_reminder"
OVERDUE_NOTICE = "overdue_notice"


def get_notification_or_404(db: Session, notification_id: int) -> Notification:
    notification = db.get(Notification, notification_id)
    if notification is None:
        raise NotFound(
            f"Notification {notification_id} does not exist",
            details={"resource": "notification", "id": notification_id},
        )
    return notification


def _create(
    db: Session,
    now: datetime.datetime,
    member_id: int,
    type_: str,
    message: str,
    *,
    loan_id: int | None = None,
    reservation_id: int | None = None,
    fee_id: int | None = None,
    reminder_date: datetime.date | None = None,
) -> Notification:
    notification = Notification(
        member_id=member_id,
        type=type_,
        message=message,
        loan_id=loan_id,
        reservation_id=reservation_id,
        fee_id=fee_id,
        created_at=now,
        reminder_date=reminder_date,
    )
    db.add(notification)
    db.flush()
    return notification


def _title_of_book(db: Session, book_id: int) -> str:
    title = db.scalar(sa.select(Book.title).where(Book.id == book_id))
    return title if title is not None else f"book {book_id}"


def _title_of_loan(db: Session, loan: Loan) -> str:
    book_id = db.scalar(sa.select(Copy.book_id).where(Copy.id == loan.copy_id))
    return _title_of_book(db, book_id) if book_id is not None else f"copy {loan.copy_id}"


# --- loans -----------------------------------------------------------------------


def notify_loan(db: Session, now: datetime.datetime, type_: str, loan: Loan) -> Notification:
    """``loan_created``, ``loan_renewed``, ``loan_returned`` and ``loan_lost``."""
    message = messages.loan_message(type_, _title_of_loan(db, loan), loan.due_date)
    return _create(db, now, loan.member_id, type_, message, loan_id=loan.id)


# --- reservations ----------------------------------------------------------------


def notify_reservation(db: Session, now: datetime.datetime, type_: str, reservation: Reservation) -> Notification:
    """``reservation_ready``, ``reservation_in_transit``, ``reservation_expired`` and ``reservation_cancelled``."""
    message = messages.reservation_message(
        type_, _title_of_book(db, reservation.book_id), reservation.hold_until, reservation.cancel_reason
    )
    return _create(db, now, reservation.member_id, type_, message, reservation_id=reservation.id)


# --- fees and payments -----------------------------------------------------------


def notify_fee_created(db: Session, now: datetime.datetime, fee: Fee) -> Notification:
    message = messages.fee_created_message(fee.kind, fee.amount)
    return _create(db, now, fee.member_id, "fee_created", message, loan_id=fee.loan_id, fee_id=fee.id)


def notify_payment_received(db: Session, now: datetime.datetime, member_id: int, amount: Decimal) -> Notification:
    return _create(db, now, member_id, "payment_received", messages.payment_received_message(amount))


def notify_fee_waived(db: Session, now: datetime.datetime, fee: Fee, waived_amount: Decimal) -> Notification:
    message = messages.fee_waived_message(fee.kind, fee.amount, waived_amount)
    return _create(db, now, fee.member_id, "fee_waived", message, loan_id=fee.loan_id, fee_id=fee.id)


# --- membership ------------------------------------------------------------------


def notify_membership_renewed(db: Session, now: datetime.datetime, member_id: int, valid_until: datetime.date) -> Notification:
    return _create(db, now, member_id, "membership_renewed", messages.membership_renewed_message(valid_until))


def notify_member_deactivated(db: Session, now: datetime.datetime, member_id: int) -> Notification:
    return _create(db, now, member_id, "member_deactivated", messages.MEMBER_DEACTIVATED_MESSAGE)


# --- reminders (LIB-NOT-05, LIB-NOT-06) -------------------------------------------


def _already_sent(db: Session, type_: str, loan_id: int, reminder_date: datetime.date) -> bool:
    stmt = sa.select(Notification.id).where(
        Notification.type == type_, Notification.loan_id == loan_id, Notification.reminder_date == reminder_date
    )
    return db.scalar(stmt.limit(1)) is not None


def _send_reminders(
    db: Session,
    now: datetime.datetime,
    type_: str,
    loans: list[Loan],
    reminder_date_of: Callable[[Loan], datetime.date],
    message_of: Callable[[str, datetime.date], str],
) -> int:
    """Notify the member of every loan that has no notification of this type for its reminder date yet."""
    sent = 0
    for loan in loans:
        reminder_date = reminder_date_of(loan)
        if _already_sent(db, type_, loan.id, reminder_date):
            continue
        message = message_of(_title_of_loan(db, loan), loan.due_date)
        _create(db, now, loan.member_id, type_, message, loan_id=loan.id, reminder_date=reminder_date)
        sent += 1
    return sent


def _open_loans(db: Session, *conditions: sa.ColumnElement[bool]) -> list[Loan]:
    return list(db.scalars(sa.select(Loan).where(Loan.status == "open", *conditions).order_by(Loan.id)).all())


def run_reminders(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]
) -> tuple[int, int]:
    """Create today's ``due_reminder`` and ``overdue_notice`` notifications; returns the two counts."""
    today = now.date()
    next_day = add_working_days(today, 1, holidays)

    due_reminders = _send_reminders(
        db, now, DUE_REMINDER, _open_loans(db, Loan.due_date == next_day),
        lambda loan: loan.due_date, messages.due_reminder_message,
    )
    overdue_notices = _send_reminders(
        db, now, OVERDUE_NOTICE, _open_loans(db, Loan.due_date < today),
        lambda loan: today, messages.overdue_notice_message,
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


# --- reading ---------------------------------------------------------------------


def mark_read(now: datetime.datetime, notification: Notification) -> Notification:
    """LIB-NOT-04: ``read_at`` is set once."""
    if notification.read_at is None:
        notification.read_at = now
    return notification


def mark_all_read(db: Session, now: datetime.datetime, member_id: int) -> int:
    result = db.execute(
        sa.update(Notification)
        .where(Notification.member_id == member_id, Notification.read_at.is_(None))
        .values(read_at=now)
    )
    return result.rowcount or 0


def unread_count(db: Session, member_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(Notification).where(
        Notification.member_id == member_id, Notification.read_at.is_(None)
    )
    return db.scalar(stmt) or 0


def notification_list_stmt(
    *, member_id: int | None = None, unread: bool | None = None, type_: str | None = None
) -> sa.Select[tuple[Notification]]:
    """LIB-NOT-03: newest first."""
    stmt = sa.select(Notification).order_by(Notification.created_at.desc(), Notification.id.desc())
    if member_id is not None:
        stmt = stmt.where(Notification.member_id == member_id)
    if unread is not None:
        stmt = stmt.where(Notification.read_at.is_(None) if unread else Notification.read_at.is_not(None))
    if type_ is not None:
        stmt = stmt.where(Notification.type == type_)
    return stmt
