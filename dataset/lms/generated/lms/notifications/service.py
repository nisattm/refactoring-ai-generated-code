"""Business logic of module 8: notifications (LIB-NOT-01 to LIB-NOT-07).

Other modules call the ``notify_*`` functions in the transaction of the event they report.
Message texts are in ``messages``, record creation in ``records`` and the daily reminders in
``reminders``.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.errors import NotFound
from lms.fines.models import Fee
from lms.loans.models import Loan
from lms.notifications import messages
from lms.notifications.models import Notification
from lms.notifications.records import create_notification, title_of_book, title_of_loan
from lms.notifications.reminders import run_reminders
from lms.reservations.models import Reservation

__all__ = [
    "get_notification_or_404",
    "mark_all_read",
    "mark_read",
    "notification_list_stmt",
    "notify_fee_created",
    "notify_fee_waived",
    "notify_loan",
    "notify_member_deactivated",
    "notify_membership_renewed",
    "notify_payment_received",
    "notify_reservation",
    "run_reminders",
    "unread_count",
]


def get_notification_or_404(db: Session, notification_id: int) -> Notification:
    notification = db.get(Notification, notification_id)
    if notification is None:
        raise NotFound(
            f"Notification {notification_id} does not exist",
            details={"resource": "notification", "id": notification_id},
        )
    return notification


# --- loans -----------------------------------------------------------------------


def notify_loan(db: Session, now: datetime.datetime, type_: str, loan: Loan) -> Notification:
    """``loan_created``, ``loan_renewed``, ``loan_returned`` and ``loan_lost``."""
    message = messages.loan_message(type_, title_of_loan(db, loan), loan.due_date)
    return create_notification(db, now, loan.member_id, type_, message, loan_id=loan.id)


# --- reservations ----------------------------------------------------------------


def notify_reservation(db: Session, now: datetime.datetime, type_: str, reservation: Reservation) -> Notification:
    """``reservation_ready``, ``reservation_in_transit``, ``reservation_expired`` and ``reservation_cancelled``."""
    message = messages.reservation_message(
        type_,
        title_of_book(db, reservation.book_id),
        reservation.hold_until,
        reservation.cancel_reason,
    )
    return create_notification(db, now, reservation.member_id, type_, message, reservation_id=reservation.id)


# --- fees and payments -----------------------------------------------------------


def notify_fee_created(db: Session, now: datetime.datetime, fee: Fee) -> Notification:
    message = messages.fee_created_message(fee.kind, fee.amount)
    return create_notification(db, now, fee.member_id, "fee_created", message, loan_id=fee.loan_id, fee_id=fee.id)


def notify_payment_received(db: Session, now: datetime.datetime, member_id: int, amount: Decimal) -> Notification:
    return create_notification(db, now, member_id, "payment_received", messages.payment_received_message(amount))


def notify_fee_waived(db: Session, now: datetime.datetime, fee: Fee, waived_amount: Decimal) -> Notification:
    message = messages.fee_waived_message(fee.kind, fee.amount, waived_amount)
    return create_notification(db, now, fee.member_id, "fee_waived", message, loan_id=fee.loan_id, fee_id=fee.id)


# --- membership ------------------------------------------------------------------


def notify_membership_renewed(db: Session, now: datetime.datetime, member_id: int, valid_until: datetime.date) -> Notification:
    message = messages.membership_renewed_message(valid_until)
    return create_notification(db, now, member_id, "membership_renewed", message)


def notify_member_deactivated(db: Session, now: datetime.datetime, member_id: int) -> Notification:
    return create_notification(db, now, member_id, "member_deactivated", messages.MEMBER_DEACTIVATED_MESSAGE)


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
