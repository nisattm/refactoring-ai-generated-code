"""Business logic of module 8: notifications (LIB-NOT-01 to LIB-NOT-07).

Other modules call the ``notify_*`` functions in the transaction of the event they report.

Shared contract of the ``notify_*`` functions that take ``type_`` and ``message``: the caller composes the
message; the function only stores the notification and links it to the entity given by the keyword argument
(the link column). The functions that take no ``message`` compose it themselves.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Container, Sequence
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
from lms.notifications.models import Notification
from lms.reservations.models import Reservation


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
    reminder_date: datetime.date | None = None,
    **links: int | None,
) -> Notification:
    """Store a notification. ``links`` maps link columns of ``Notification`` (``loan_id``, ...) to ids."""
    notification = Notification(
        member_id=member_id,
        type=type_,
        message=message,
        created_at=now,
        reminder_date=reminder_date,
        **links,
    )
    db.add(notification)
    db.flush()
    return notification


def _exists(db: Session, *conditions: sa.ColumnElement[bool]) -> bool:
    """True if a notification matches all ``conditions``."""
    return db.scalar(sa.select(Notification.id).where(*conditions).limit(1)) is not None


def _title_of_book(db: Session, book_id: int) -> str:
    title = db.scalar(sa.select(Book.title).where(Book.id == book_id))
    return title if title is not None else f"book {book_id}"


def _title_of_loan(db: Session, loan: Loan) -> str:
    row = db.execute(
        sa.select(Copy.book_id, Book.title)
        .select_from(Copy)
        .outerjoin(Book, Book.id == Copy.book_id)
        .where(Copy.id == loan.copy_id)
    ).first()
    if row is None:
        return f"copy {loan.copy_id}"
    book_id, title = row
    return title if title is not None else f"book {book_id}"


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
    message = template.format(title=_title_of_loan(db, loan), due=loan.due_date.isoformat())
    return _create(db, now, loan.member_id, type_, message, loan_id=loan.id)


# --- reservations ----------------------------------------------------------------


def _reservation_ready(title: str, reservation: Reservation, hold: str | None) -> str:
    return f'Your reservation of "{title}" is ready for pickup until {hold}.'


def _reservation_in_transit(title: str, reservation: Reservation, hold: str | None) -> str:
    return f'A copy of "{title}" is on its way to your pickup branch.'


def _reservation_expired(title: str, reservation: Reservation, hold: str | None) -> str:
    return f'Your reservation of "{title}" expired because it was not collected by {hold}.'


def _reservation_delayed(title: str, reservation: Reservation, hold: str | None) -> str:  # LIB-INV-20
    return f'Your reservation of "{title}" is delayed: the copy held for you could not be found.'


def _reservation_cancelled(title: str, reservation: Reservation, hold: str | None) -> str:
    message = f'Your reservation of "{title}" was cancelled ({reservation.cancel_reason}).'
    if hold is not None:
        message += f" The hold ran until {hold}."
    return message


_RESERVATION_MESSAGES: dict[str, Callable[[str, Reservation, str | None], str]] = {
    "reservation_ready": _reservation_ready,
    "reservation_in_transit": _reservation_in_transit,
    "reservation_expired": _reservation_expired,
    "reservation_delayed": _reservation_delayed,
    "reservation_cancelled": _reservation_cancelled,
}


def notify_reservation(db: Session, now: datetime.datetime, type_: str, reservation: Reservation) -> Notification:
    """``reservation_ready``, ``reservation_in_transit``, ``reservation_expired``, ``reservation_cancelled`` and
    ``reservation_delayed``."""
    title = _title_of_book(db, reservation.book_id)
    hold = reservation.hold_until.isoformat() if reservation.hold_until is not None else None
    # Any other type is composed like a cancellation.
    build = _RESERVATION_MESSAGES.get(type_, _reservation_cancelled)
    return _create(db, now, reservation.member_id, type_, build(title, reservation, hold), reservation_id=reservation.id)


# --- fees and payments -----------------------------------------------------------


def notify_fee_created(db: Session, now: datetime.datetime, fee: Fee) -> Notification:
    message = f"A {fee.kind.replace('_', ' ')} of {format_amount(fee.amount)} TRY was added to your account."
    return _create(
        db, now, fee.member_id, "fee_created", message,
        loan_id=fee.loan_id, fee_id=fee.id, equipment_loan_id=fee.equipment_loan_id,
        ill_request_id=fee.ill_request_id, card_id=fee.card_id,
    )


def notify_payment_received(db: Session, now: datetime.datetime, member_id: int, amount: Decimal) -> Notification:
    message = f"Your payment of {format_amount(amount)} TRY was received."
    return _create(db, now, member_id, "payment_received", message)


def notify_fee_waived(db: Session, now: datetime.datetime, fee: Fee, waived_amount: Decimal) -> Notification:
    message = (
        f"Your {fee.kind.replace('_', ' ')} of {format_amount(fee.amount)} TRY was waived "
        f"(waived amount {format_amount(waived_amount)} TRY)."
    )
    return _create(db, now, fee.member_id, "fee_waived", message, loan_id=fee.loan_id, fee_id=fee.id)


# --- membership ------------------------------------------------------------------


def notify_membership_renewed(db: Session, now: datetime.datetime, member_id: int, valid_until: datetime.date) -> Notification:
    message = f"Your membership was renewed. It is valid until {valid_until.isoformat()}."
    return _create(db, now, member_id, "membership_renewed", message)


def notify_member_deactivated(db: Session, now: datetime.datetime, member_id: int) -> Notification:
    return _create(db, now, member_id, "member_deactivated", "Your membership was deactivated.")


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
    and ``room_reminder``."""
    return _create(db, now, member_id, type_, message, room_booking_id=room_booking_id)


def room_reminder_sent(db: Session, room_booking_id: int, member_id: int) -> bool:
    return _exists(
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
    ``equipment_reservation_cancelled``, ``equipment_reservation_expired`` and ``equipment_overdue``."""
    return _create(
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
    return _exists(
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
    and ``digital_loan_due_soon``."""
    return _create(
        db, now, member_id, type_, message, digital_loan_id=digital_loan_id, digital_hold_id=digital_hold_id
    )


def digital_due_soon_sent(db: Session, digital_loan_id: int) -> bool:
    return _exists(
        db, Notification.type == "digital_loan_due_soon", Notification.digital_loan_id == digital_loan_id
    )


# --- interlibrary loans (LIB-ILL-36) ---------------------------------------------


def notify_ill(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, ill_request_id: int
) -> Notification:
    """``ill_request_rejected``, ``ill_request_cancelled``, ``ill_request_received``, ``ill_request_uncollected``
    and ``ill_renewal_answered``."""
    return _create(db, now, member_id, type_, message, ill_request_id=ill_request_id)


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
    """``event_cancelled``, ``event_changed``, ``event_promoted``, ``event_reminder`` and ``event_ban_started``."""
    return _create(
        db, now, member_id, type_, message, event_id=event_id, event_registration_id=event_registration_id
    )


def event_reminder_sent(db: Session, event_registration_id: int) -> bool:
    return _exists(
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
    """``course_enrolled``, ``course_activated``, ``reserve_item_available`` and ``reserve_overdue``."""
    return _create(db, now, member_id, type_, message, course_id=course_id, reserve_loan_id=reserve_loan_id)


def reserve_overdue_notice_sent(db: Session, reserve_loan_id: int) -> bool:
    return _exists(
        db, Notification.type == "reserve_overdue", Notification.reserve_loan_id == reserve_loan_id
    )


# --- donations (LIB-DON-41) ----------------------------------------------------------


def notify_donation(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, donation_id: int
) -> Notification:
    """``donation_reviewed``, ``donation_received``, ``donation_expired`` and ``donor_level_reached``."""
    return _create(db, now, member_id, type_, message, donation_id=donation_id)


# --- purchase suggestions (LIB-SUG-42) -----------------------------------------------


def notify_suggestion(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, suggestion_id: int
) -> Notification:
    """``suggestion_approved``, ``suggestion_rejected``, ``suggestion_ordered``, ``suggestion_available`` and
    ``suggestion_expired``."""
    return _create(db, now, member_id, type_, message, suggestion_id=suggestion_id)


# --- reading programs (LIB-RDP-42) ---------------------------------------------------


def notify_program(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, program_id: int
) -> Notification:
    """``program_completed``, ``program_level_reached``, ``program_cancelled`` and ``program_ending``; the message
    contains the program name."""
    return _create(db, now, member_id, type_, message, program_id=program_id)


# --- announcements and messages (LIB-MSG-37) -----------------------------------------


def notify_announcement(
    db: Session, now: datetime.datetime, member_id: int, title: str, *, announcement_id: int
) -> Notification:
    """``announcement`` for an important announcement that became live (LIB-MSG-06)."""
    return _create(
        db, now, member_id, "announcement", f'New important announcement: "{title}".', announcement_id=announcement_id
    )


def notify_message_reply(
    db: Session, now: datetime.datetime, member_id: int, subject: str, *, thread_id: int
) -> Notification:
    """``message_reply`` for a staff reply that is not an internal note (LIB-MSG-18)."""
    return _create(
        db, now, member_id, "message_reply", f'The library replied to your message "{subject}".', thread_id=thread_id
    )


# --- member cards and building access (LIB-ACC-42) -----------------------------------


def notify_access(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, card_id: int | None = None
) -> Notification:
    """``card_issued``, ``access_banned`` and ``lost_card_used``; the message contains the card number or the end
    date of the ban."""
    return _create(db, now, member_id, type_, message, card_id=card_id)


# --- printing and copying (LIB-PRT-42) -----------------------------------------------


def notify_printing(
    db: Session, now: datetime.datetime, member_id: int, type_: str, message: str, *, print_job_id: int
) -> Notification:
    """``print_job_cancelled``, ``print_job_expired`` and ``print_job_failed``; the message contains the job
    title."""
    return _create(db, now, member_id, type_, message, print_job_id=print_job_id)


# --- reminders (LIB-NOT-05, LIB-NOT-06) -------------------------------------------


def _already_sent(db: Session, type_: str, loan_id: int, reminder_date: datetime.date) -> bool:
    return _exists(
        db,
        Notification.type == type_,
        Notification.loan_id == loan_id,
        Notification.reminder_date == reminder_date,
    )


def _send_loan_notices(
    db: Session,
    now: datetime.datetime,
    loans: Sequence[Loan],
    type_: str,
    reminder_date_of: Callable[[Loan], datetime.date],
    compose: Callable[[str, Loan], str],
) -> int:
    """Create a ``type_`` notification for each of ``loans`` not yet notified for its reminder date."""
    sent = 0
    for loan in loans:
        reminder_date = reminder_date_of(loan)
        if _already_sent(db, type_, loan.id, reminder_date):
            continue
        message = compose(_title_of_loan(db, loan), loan)
        _create(db, now, loan.member_id, type_, message, loan_id=loan.id, reminder_date=reminder_date)
        sent += 1
    return sent


def _send_due_reminders(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date]
) -> int:
    next_day = add_working_days(now.date(), 1, holidays)
    loans = db.scalars(
        sa.select(Loan).where(Loan.status == "open", Loan.due_date == next_day).order_by(Loan.id)
    ).all()
    return _send_loan_notices(
        db, now, loans, "due_reminder",
        lambda loan: loan.due_date,
        lambda title, loan: f'Your loan of "{title}" is due on {loan.due_date.isoformat()}.',
    )


def _send_overdue_notices(db: Session, now: datetime.datetime) -> int:
    today = now.date()
    loans = db.scalars(
        sa.select(Loan).where(Loan.status == "open", Loan.due_date < today).order_by(Loan.id)
    ).all()
    return _send_loan_notices(
        db, now, loans, "overdue_notice",
        lambda loan: today,
        lambda title, loan: f'Your loan of "{title}" was due on {loan.due_date.isoformat()} and is overdue.',
    )


def run_reminders(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]
) -> tuple[int, int]:
    """Create today's ``due_reminder`` and ``overdue_notice`` notifications; returns the two counts."""
    due_reminders = _send_due_reminders(db, now, holidays)
    overdue_notices = _send_overdue_notices(db, now)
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
