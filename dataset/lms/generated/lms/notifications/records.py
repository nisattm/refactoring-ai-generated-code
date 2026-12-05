"""Storage helpers of module 8: creating notification records and looking them up."""

from __future__ import annotations

import datetime
from typing import TypedDict, Unpack

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book, Copy
from lms.loans.models import Loan
from lms.notifications.models import Notification


class NotificationRefs(TypedDict, total=False):
    """The entities a notification is about; every key is a column of ``Notification``."""

    loan_id: int | None
    reservation_id: int | None
    fee_id: int | None
    room_booking_id: int | None
    equipment_loan_id: int | None
    equipment_reservation_id: int | None
    digital_loan_id: int | None
    digital_hold_id: int | None
    ill_request_id: int | None
    event_id: int | None
    event_registration_id: int | None
    course_id: int | None
    reserve_loan_id: int | None
    donation_id: int | None
    suggestion_id: int | None
    program_id: int | None
    announcement_id: int | None
    thread_id: int | None
    card_id: int | None
    print_job_id: int | None
    reminder_date: datetime.date | None


def create_notification(
    db: Session,
    now: datetime.datetime,
    member_id: int,
    type_: str,
    message: str,
    **refs: Unpack[NotificationRefs],
) -> Notification:
    notification = Notification(member_id=member_id, type=type_, message=message, created_at=now, **refs)
    db.add(notification)
    db.flush()
    return notification


def notification_exists(db: Session, *conditions: sa.ColumnElement[bool]) -> bool:
    """Whether a notification matching all ``conditions`` was stored already."""
    return db.scalar(sa.select(Notification.id).where(*conditions).limit(1)) is not None


def book_title(db: Session, book_id: int) -> str:
    title = db.scalar(sa.select(Book.title).where(Book.id == book_id))
    return title if title is not None else f"book {book_id}"


def loan_title(db: Session, loan: Loan) -> str:
    book_id = db.scalar(sa.select(Copy.book_id).where(Copy.id == loan.copy_id))
    return book_title(db, book_id) if book_id is not None else f"copy {loan.copy_id}"
