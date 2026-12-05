"""Business logic of module 8: notifications (LIB-NOT-01 to LIB-NOT-07).

Other modules call the ``notify_*`` functions in the transaction of the event they report. Storage helpers live in
``records``, reminders in ``reminders`` and reading/listing in ``reading``; they are re-exported here.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from lms.core.money import format_amount
from lms.fines.models import Fee
from lms.loans.models import Loan
from lms.notifications.models import Notification
from lms.notifications.reading import (
    get_notification_or_404,
    mark_all_read,
    mark_read,
    notification_list_stmt,
    unread_count,
)
from lms.notifications.records import book_title, create_notification, loan_title, notification_exists
from lms.notifications.reminders import run_reminders
from lms.reservations.models import Reservation

__all__ = [
    "digital_due_soon_sent",
    "equipment_overdue_notice_sent",
    "event_reminder_sent",
    "get_notification_or_404",
    "mark_all_read",
    "mark_read",
    "notification_list_stmt",
    "notify_access",
    "notify_announcement",
    "notify_course",
    "notify_digital",
    "notify_donation",
    "notify_equipment",
    "notify_event",
    "notify_fee_created",
    "notify_fee_waived",
    "notify_ill",
    "notify_loan",
    "notify_member_deactivated",
    "notify_membership_renewed",
    "notify_message_reply",
    "notify_payment_received",
    "notify_printing",
    "notify_program",
    "notify_reservation",
    "notify_room",
    "notify_suggestion",
    "reserve_overdue_notice_sent",
    "room_reminder_sent",
    "run_reminders",
    "unread_count",
]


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
    message = template.format(title=loan_title(db, loan), due=loan.due_date.isoformat())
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
    title = book_title(db, reservation.book_id)
    message = _reservation_message(type_, title, reservation)
    return create_notification(db, now, reservation.member_id, type_, message, reservation_id=reservation.id)


# --- fees and payments -----------------------------------------------------------


def _fee_label(fee: Fee) -> str:
    return fee.kind.replace("_", " ")


def notify_fee_created(db: Session, now: datetime.datetime, fee: Fee) -> Notification:
    message = f"A {_fee_label(fee)} of {format_amount(fee.amount)} TRY was added to your account."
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
        f"Your {_fee_label(fee)} of {format_amount(fee.amount)} TRY was waived "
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


# --- study rooms (LIB-ROOM-41, LIB-ROOM-42) ---------------------------------------


def notify_room(
    db: Session,
    now: datetime.datetime,
    member_id: int,
    type_: str,
    message: str,
    *,
    room_booking_id: int | None = None,
) -> Notification:
    """``room_booking_cancelled``, ``room_no_show``, ``room_ban_started``, ``room_participant_added``
    and ``room_reminder``; the caller composes the message."""
    return create_notification(db, now, member_id, type_, message, room_booking_id=room_booking_id)


def room_reminder_sent(db: Session, room_booking_id: int, member_id: int) -> bool:
    return notification_exists(
        db,
        Notification.type == "room_reminder",
        Notification.room_booking_id == room_booking_id,
        Notification.member_id == member_id,
    )


# --- equipment (LIB-EQ-32, LIB-EQ-38) ---------------------------------------------


def notify_equipment(
    db: Session,
    now: datetime.datetime,
    member_id: int,
    type_: str,
    message: str,
    *,
    equipment_loan_id: int | None = None,
    equipment_reservation_id: int | None = None,
    reminder_date: datetime.date | None = None,
) -> Notification:
    """``equipment_loan_created``, ``equipment_loan_returned``, ``equipment_loan_lost``,
    ``equipment_reservation_cancelled``, ``equipment_reservation_expired`` and ``equipment_overdue``;
    the caller composes the message."""
    return create_notification(
        db,
        now,
        member_id,
        type_,
        message,
        equipment_loan_id=equipment_loan_id,
        equipment_reservation_id=equipment_reservation_id,
        reminder_date=reminder_date,
    )


def equipment_overdue_notice_sent(db: Session, equipment_loan_id: int, day: datetime.date) -> bool:
    return notification_exists(
        db,
        Notification.type == "equipment_overdue",
        Notification.equipment_loan_id == equipment_loan_id,
        Notification.reminder_date == day,
    )


# --- digital resources (LIB-DIG-33, LIB-DIG-34) -----------------------------------


def notify_digital(
    db: Session,
    now: datetime.datetime,
    member_id: int,
    type_: str,
    message: str,
    *,
    digital_loan_id: int | None = None,
    digital_hold_id: int | None = None,
) -> Notification:
    """``digital_hold_ready``, ``digital_hold_expired``, ``digital_hold_cancelled``, ``digital_loan_expired``
    and ``digital_loan_due_soon``; the caller composes the message."""
    return create_notification(
        db, now, member_id, type_, message, digital_loan_id=digital_loan_id, digital_hold_id=digital_hold_id
    )


def digital_due_soon_sent(db: Session, digital_loan_id: int) -> bool:
    return notification_exists(
        db, Notification.type == "digital_loan_due_soon", Notification.digital_loan_id == digital_loan_id
    )


# --- interlibrary loans (LIB-ILL-36) ---------------------------------------------


def notify_ill(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, ill_request_id: int
) -> Notification:
    """``ill_request_rejected``, ``ill_request_cancelled``, ``ill_request_received``, ``ill_request_uncollected``
    and ``ill_renewal_answered``; the caller composes the message."""
    return create_notification(db, now, member_id, type_, message, ill_request_id=ill_request_id)


# --- events (LIB-EVT-44) ---------------------------------------------------------


def notify_event(
    db: Session,
    now: datetime.datetime,
    member_id: int,
    type_: str,
    message: str,
    *,
    event_id: int | None = None,
    event_registration_id: int | None = None,
) -> Notification:
    """``event_cancelled``, ``event_changed``, ``event_promoted``, ``event_reminder`` and ``event_ban_started``;
    the caller composes the message."""
    return create_notification(
        db, now, member_id, type_, message, event_id=event_id, event_registration_id=event_registration_id
    )


def event_reminder_sent(db: Session, event_registration_id: int) -> bool:
    return notification_exists(
        db, Notification.type == "event_reminder", Notification.event_registration_id == event_registration_id
    )


# --- course reserves (LIB-CRS-44) ------------------------------------------------


def notify_course(
    db: Session,
    now: datetime.datetime,
    member_id: int,
    type_: str,
    message: str,
    *,
    course_id: int,
    reserve_loan_id: int | None = None,
) -> Notification:
    """``course_enrolled``, ``course_activated``, ``reserve_item_available`` and ``reserve_overdue``;
    the caller composes the message."""
    return create_notification(
        db, now, member_id, type_, message, course_id=course_id, reserve_loan_id=reserve_loan_id
    )


def reserve_overdue_notice_sent(db: Session, reserve_loan_id: int) -> bool:
    return notification_exists(
        db, Notification.type == "reserve_overdue", Notification.reserve_loan_id == reserve_loan_id
    )


# --- donations (LIB-DON-41) ----------------------------------------------------------


def notify_donation(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, donation_id: int
) -> Notification:
    """``donation_reviewed``, ``donation_received``, ``donation_expired`` and ``donor_level_reached``;
    the caller composes the message."""
    return create_notification(db, now, member_id, type_, message, donation_id=donation_id)


# --- purchase suggestions (LIB-SUG-42) -----------------------------------------------


def notify_suggestion(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, suggestion_id: int
) -> Notification:
    """``suggestion_approved``, ``suggestion_rejected``, ``suggestion_ordered``, ``suggestion_available`` and
    ``suggestion_expired``."""
    return create_notification(db, now, member_id, type_, message, suggestion_id=suggestion_id)


# --- reading programs (LIB-RDP-42) ---------------------------------------------------


def notify_program(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, program_id: int
) -> Notification:
    """``program_completed``, ``program_level_reached``, ``program_cancelled`` and ``program_ending``; the caller
    composes the message, which contains the program name."""
    return create_notification(db, now, member_id, type_, message, program_id=program_id)


# --- announcements and messages (LIB-MSG-37) -----------------------------------------


def notify_announcement(
    db: Session, now: datetime.datetime, member_id: int, title: str, *, announcement_id: int
) -> Notification:
    """``announcement`` for an important announcement that became live (LIB-MSG-06)."""
    message = f'New important announcement: "{title}".'
    return create_notification(db, now, member_id, "announcement", message, announcement_id=announcement_id)


def notify_message_reply(
    db: Session, now: datetime.datetime, member_id: int, subject: str, *, thread_id: int
) -> Notification:
    """``message_reply`` for a staff reply that is not an internal note (LIB-MSG-18)."""
    message = f'The library replied to your message "{subject}".'
    return create_notification(db, now, member_id, "message_reply", message, thread_id=thread_id)


# --- member cards and building access (LIB-ACC-42) -----------------------------------


def notify_access(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, card_id: int | None = None
) -> Notification:
    """``card_issued``, ``access_banned`` and ``lost_card_used``; the caller composes the message, which
    contains the card number or the end date of the ban."""
    return create_notification(db, now, member_id, type_, message, card_id=card_id)


# --- printing and copying (LIB-PRT-42) -----------------------------------------------


def notify_printing(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, print_job_id: int
) -> Notification:
    """``print_job_cancelled``, ``print_job_expired`` and ``print_job_failed``; the caller composes the message,
    which contains the job title."""
    return create_notification(db, now, member_id, type_, message, print_job_id=print_job_id)
