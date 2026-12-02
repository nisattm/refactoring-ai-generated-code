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
from lms.core.money import format_amount
from lms.fines.models import Fee
from lms.loans.models import Loan
from lms.notifications import notification_types as nt
from lms.notifications.models import Notification
from lms.reservations.models import Reservation


def _not_found(resource: str, resource_id: int) -> NotFound:
    return NotFound(
        f"{resource.capitalize()} {resource_id} does not exist",
        details={"resource": resource, "id": resource_id},
    )


def get_notification_or_404(db: Session, notification_id: int) -> Notification:
    notification = db.get(Notification, notification_id)
    if notification is None:
        raise _not_found("notification", notification_id)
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


def _loan_created_message(title: str, due: str) -> str:
    return f'You borrowed "{title}". It is due on {due}.'


def _loan_renewed_message(title: str, due: str) -> str:
    return f'Your loan of "{title}" was renewed. The new due date is {due}.'


def _loan_returned_message(title: str, due: str) -> str:
    return f'You returned "{title}" (due date {due}).'


def _loan_lost_message(title: str, due: str) -> str:
    return f'Your loan of "{title}" (due date {due}) was reported as lost.'


_LOAN_MESSAGES: dict[str, Callable[[str, str], str]] = {
    nt.LOAN_CREATED: _loan_created_message,
    nt.LOAN_RENEWED: _loan_renewed_message,
    nt.LOAN_RETURNED: _loan_returned_message,
    nt.LOAN_LOST: _loan_lost_message,
}


def notify_loan(db: Session, now: datetime.datetime, type_: str, loan: Loan) -> Notification:
    """``loan_created``, ``loan_renewed``, ``loan_returned`` and ``loan_lost``."""
    build_message = _LOAN_MESSAGES.get(type_)
    if build_message is None:
        raise KeyError(f"Unknown loan notification type: {type_!r}")
    message = build_message(_title_of_loan(db, loan), loan.due_date.isoformat())
    return _create(db, now, loan.member_id, type_, message, loan_id=loan.id)


# --- reservations ----------------------------------------------------------------


def _reservation_ready_message(title: str, reservation: Reservation, hold: str | None) -> str:
    return f'Your reservation of "{title}" is ready for pickup until {hold}.'


def _reservation_in_transit_message(title: str, reservation: Reservation, hold: str | None) -> str:
    return f'A copy of "{title}" is on its way to your pickup branch.'


def _reservation_expired_message(title: str, reservation: Reservation, hold: str | None) -> str:
    return f'Your reservation of "{title}" expired because it was not collected by {hold}.'


def _reservation_cancelled_message(title: str, reservation: Reservation, hold: str | None) -> str:
    message = f'Your reservation of "{title}" was cancelled ({reservation.cancel_reason}).'
    if hold is not None:
        message += f" The hold ran until {hold}."
    return message


_RESERVATION_MESSAGES: dict[str, Callable[[str, Reservation, str | None], str]] = {
    nt.RESERVATION_READY: _reservation_ready_message,
    nt.RESERVATION_IN_TRANSIT: _reservation_in_transit_message,
    nt.RESERVATION_EXPIRED: _reservation_expired_message,
    nt.RESERVATION_CANCELLED: _reservation_cancelled_message,
}


def notify_reservation(db: Session, now: datetime.datetime, type_: str, reservation: Reservation) -> Notification:
    """``reservation_ready``, ``reservation_in_transit``, ``reservation_expired`` and ``reservation_cancelled``."""
    build_message = _RESERVATION_MESSAGES.get(type_)
    if build_message is None:
        raise KeyError(f"Unknown reservation notification type: {type_!r}")
    title = _title_of_book(db, reservation.book_id)
    hold = reservation.hold_until.isoformat() if reservation.hold_until is not None else None
    message = build_message(title, reservation, hold)
    return _create(db, now, reservation.member_id, type_, message, reservation_id=reservation.id)


# --- fees and payments -----------------------------------------------------------


def _fee_label(fee: Fee) -> str:
    """E.g. ``late fee of 5.00 TRY``."""
    return f"{fee.kind.replace('_', ' ')} of {format_amount(fee.amount)} TRY"


def notify_fee_created(db: Session, now: datetime.datetime, fee: Fee) -> Notification:
    message = f"A {_fee_label(fee)} was added to your account."
    return _create(db, now, fee.member_id, nt.FEE_CREATED, message, loan_id=fee.loan_id, fee_id=fee.id)


def notify_payment_received(db: Session, now: datetime.datetime, member_id: int, amount: Decimal) -> Notification:
    message = f"Your payment of {format_amount(amount)} TRY was received."
    return _create(db, now, member_id, nt.PAYMENT_RECEIVED, message)


def notify_fee_waived(db: Session, now: datetime.datetime, fee: Fee, waived_amount: Decimal) -> Notification:
    message = f"Your {_fee_label(fee)} was waived (waived amount {format_amount(waived_amount)} TRY)."
    return _create(db, now, fee.member_id, nt.FEE_WAIVED, message, loan_id=fee.loan_id, fee_id=fee.id)


# --- membership ------------------------------------------------------------------


def notify_membership_renewed(db: Session, now: datetime.datetime, member_id: int, valid_until: datetime.date) -> Notification:
    message = f"Your membership was renewed. It is valid until {valid_until.isoformat()}."
    return _create(db, now, member_id, nt.MEMBERSHIP_RENEWED, message)


def notify_member_deactivated(db: Session, now: datetime.datetime, member_id: int) -> Notification:
    return _create(db, now, member_id, nt.MEMBER_DEACTIVATED, "Your membership was deactivated.")


# --- reminders (LIB-NOT-05, LIB-NOT-06) -------------------------------------------


def _already_sent(db: Session, type_: str, loan_id: int, reminder_date: datetime.date) -> bool:
    stmt = sa.select(Notification.id).where(
        Notification.type == type_, Notification.loan_id == loan_id, Notification.reminder_date == reminder_date
    )
    return db.scalar(stmt.limit(1)) is not None


def _due_reminder_message(title: str, loan: Loan) -> str:
    return f'Your loan of "{title}" is due on {loan.due_date.isoformat()}.'


def _overdue_notice_message(title: str, loan: Loan) -> str:
    return f'Your loan of "{title}" was due on {loan.due_date.isoformat()} and is overdue.'


def _send_once_per_loan(
    db: Session,
    now: datetime.datetime,
    type_: str,
    loan_stmt: sa.Select[tuple[Loan]],
    reminder_date_of: Callable[[Loan], datetime.date],
    build_message: Callable[[str, Loan], str],
) -> int:
    """Create a ``type_`` notification for each loan of ``loan_stmt`` not yet notified for its reminder date."""
    sent = 0
    for loan in db.scalars(loan_stmt.order_by(Loan.id)).all():
        reminder_date = reminder_date_of(loan)
        if _already_sent(db, type_, loan.id, reminder_date):
            continue
        message = build_message(_title_of_loan(db, loan), loan)
        _create(db, now, loan.member_id, type_, message, loan_id=loan.id, reminder_date=reminder_date)
        sent += 1
    return sent


def _send_due_reminders(
    db: Session, now: datetime.datetime, next_working_day: datetime.date
) -> int:
    stmt = sa.select(Loan).where(Loan.status == "open", Loan.due_date == next_working_day)
    return _send_once_per_loan(
        db, now, nt.DUE_REMINDER, stmt, lambda loan: loan.due_date, _due_reminder_message
    )


def _send_overdue_notices(db: Session, now: datetime.datetime, today: datetime.date) -> int:
    stmt = sa.select(Loan).where(Loan.status == "open", Loan.due_date < today)
    return _send_once_per_loan(
        db, now, nt.OVERDUE_NOTICE, stmt, lambda loan: today, _overdue_notice_message
    )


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


# --- reading ---------------------------------------------------------------------


def mark_read(now: datetime.datetime, notification: Notification) -> Notification:
    """LIB-NOT-04: ``read_at`` is set once."""
    if notification.read_at is None:
        notification.read_at = now
    return notification


def _unread_clause() -> sa.ColumnElement[bool]:
    return Notification.read_at.is_(None)


def mark_all_read(db: Session, now: datetime.datetime, member_id: int) -> int:
    result = db.execute(
        sa.update(Notification)
        .where(Notification.member_id == member_id, _unread_clause())
        .values(read_at=now)
    )
    return result.rowcount or 0


def unread_count(db: Session, member_id: int) -> int:
    stmt = sa.select(sa.func.count()).select_from(Notification).where(
        Notification.member_id == member_id, _unread_clause()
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
        stmt = stmt.where(_unread_clause() if unread else Notification.read_at.is_not(None))
    if type_ is not None:
        stmt = stmt.where(Notification.type == type_)
    return stmt
