"""Notifications of the feature modules (rooms, equipment, digital, ILL, events, courses, donations, suggestions,
programs, messaging, access, printing).

The calling module composes the message, except for announcements and message replies. The ``*_sent`` functions
let a module's scheduled process avoid sending the same notice twice.
"""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.notifications.models import Notification
from lms.notifications.records import create_notification, notification_exists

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
        "room_reminder",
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
        "equipment_overdue",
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
    return notification_exists(db, "digital_loan_due_soon", Notification.digital_loan_id == digital_loan_id)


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
    return notification_exists(db, "event_reminder", Notification.event_registration_id == event_registration_id)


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
    return notification_exists(db, "reserve_overdue", Notification.reserve_loan_id == reserve_loan_id)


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
    return create_notification(
        db, now, member_id, "announcement", f'New important announcement: "{title}".', announcement_id=announcement_id
    )


def notify_message_reply(
    db: Session, now: datetime.datetime, member_id: int, subject: str, *, thread_id: int
) -> Notification:
    """``message_reply`` for a staff reply that is not an internal note (LIB-MSG-18)."""
    return create_notification(
        db, now, member_id, "message_reply", f'The library replied to your message "{subject}".', thread_id=thread_id
    )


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
