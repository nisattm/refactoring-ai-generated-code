"""Notifications whose message is composed here: loans, reservations, fees and payments, membership."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book, Copy
from lms.core.money import format_amount
from lms.fines.models import Fee
from lms.loans.models import Loan
from lms.notifications.models import Notification
from lms.notifications.records import create_notification
from lms.reservations.models import Reservation


def title_of_book(db: Session, book_id: int) -> str:
    title = db.scalar(sa.select(Book.title).where(Book.id == book_id))
    return title if title is not None else f"book {book_id}"


def title_of_loan(db: Session, loan: Loan) -> str:
    book_id = db.scalar(sa.select(Copy.book_id).where(Copy.id == loan.copy_id))
    return title_of_book(db, book_id) if book_id is not None else f"copy {loan.copy_id}"


def _fee_kind(fee: Fee) -> str:
    return fee.kind.replace("_", " ")


# --- loans -----------------------------------------------------------------------


_LOAN_MESSAGES = {
    "loan_created": 'You borrowed "{title}". It is due on {due}.',
    "loan_renewed": 'Your loan of "{title}" was renewed. The new due date is {due}.',
    "loan_returned": 'You returned "{title}" (due date {due}).',
    "loan_lost": 'Your loan of "{title}" (due date {due}) was reported as lost.',
}


def notify_loan(db: Session, now: datetime.datetime, type_: str, loan: Loan) -> Notification:
    """``loan_created``, ``loan_renewed``, ``loan_returned`` and ``loan_lost``."""
    template = _LOAN_MESSAGES[type_]
    message = template.format(title=title_of_loan(db, loan), due=loan.due_date.isoformat())
    return create_notification(db, now, loan.member_id, type_, message, loan_id=loan.id)


# --- reservations ----------------------------------------------------------------


def _reservation_message(type_: str, title: str, reservation: Reservation) -> str:
    hold = reservation.hold_until.isoformat() if reservation.hold_until is not None else None
    if type_ == "reservation_ready":
        return f'Your reservation of "{title}" is ready for pickup until {hold}.'
    if type_ == "reservation_in_transit":
        return f'A copy of "{title}" is on its way to your pickup branch.'
    if type_ == "reservation_expired":
        return f'Your reservation of "{title}" expired because it was not collected by {hold}.'
    if type_ == "reservation_delayed":  # LIB-INV-20
        return f'Your reservation of "{title}" is delayed: the copy held for you could not be found.'
    message = f'Your reservation of "{title}" was cancelled ({reservation.cancel_reason}).'
    if hold is not None:
        message += f" The hold ran until {hold}."
    return message


def notify_reservation(db: Session, now: datetime.datetime, type_: str, reservation: Reservation) -> Notification:
    """``reservation_ready``, ``reservation_in_transit``, ``reservation_expired``, ``reservation_cancelled`` and
    ``reservation_delayed``."""
    title = title_of_book(db, reservation.book_id)
    message = _reservation_message(type_, title, reservation)
    return create_notification(db, now, reservation.member_id, type_, message, reservation_id=reservation.id)


# --- fees and payments -----------------------------------------------------------


def notify_fee_created(db: Session, now: datetime.datetime, fee: Fee) -> Notification:
    message = f"A {_fee_kind(fee)} of {format_amount(fee.amount)} TRY was added to your account."
    return create_notification(
        db, now, fee.member_id, "fee_created", message,
        loan_id=fee.loan_id, fee_id=fee.id, equipment_loan_id=fee.equipment_loan_id,
        ill_request_id=fee.ill_request_id, card_id=fee.card_id,
    )


def notify_payment_received(db: Session, now: datetime.datetime, member_id: int, amount: Decimal) -> Notification:
    message = f"Your payment of {format_amount(amount)} TRY was received."
    return create_notification(db, now, member_id, "payment_received", message)


def notify_fee_waived(db: Session, now: datetime.datetime, fee: Fee, waived_amount: Decimal) -> Notification:
    message = (
        f"Your {_fee_kind(fee)} of {format_amount(fee.amount)} TRY was waived "
        f"(waived amount {format_amount(waived_amount)} TRY)."
    )
    return create_notification(db, now, fee.member_id, "fee_waived", message, loan_id=fee.loan_id, fee_id=fee.id)


# --- membership ------------------------------------------------------------------


def notify_membership_renewed(
    db: Session, now: datetime.datetime, member_id: int, valid_until: datetime.date
) -> Notification:
    message = f"Your membership was renewed. It is valid until {valid_until.isoformat()}."
    return create_notification(db, now, member_id, "membership_renewed", message)


def notify_member_deactivated(db: Session, now: datetime.datetime, member_id: int) -> Notification:
    return create_notification(db, now, member_id, "member_deactivated", "Your membership was deactivated.")
