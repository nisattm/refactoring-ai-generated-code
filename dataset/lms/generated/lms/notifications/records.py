"""Storage helpers shared by the notification services: creating records and looking up titles."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Book, Copy
from lms.loans.models import Loan
from lms.notifications.models import Notification


def create_notification(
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


def title_of_book(db: Session, book_id: int) -> str:
    title = db.scalar(sa.select(Book.title).where(Book.id == book_id))
    return title if title is not None else f"book {book_id}"


def title_of_loan(db: Session, loan: Loan) -> str:
    book_id = db.scalar(sa.select(Copy.book_id).where(Copy.id == loan.copy_id))
    return title_of_book(db, book_id) if book_id is not None else f"copy {loan.copy_id}"
