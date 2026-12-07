"""Overdue notices and end of courses (LIB-CRS-33)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.timeutil import format_datetime
from lms.courses.accrual import overdue_clause
from lms.courses.common import audit
from lms.courses.courses import finish_close
from lms.courses.models import COURSE_ACTIVE, Course, ReserveLoan
from lms.courses.queries import loan_labels, open_loan_ids
from lms.courses.schemas import ProcessOut
from lms.notifications.service import notify_course, reserve_overdue_notice_sent


def _ended_active_courses(db: Session, now: datetime.datetime) -> list[Course]:
    """The ``active`` courses whose end date is before today, in order of ``id``."""
    stmt = sa.select(Course).where(Course.status == COURSE_ACTIVE, Course.ends_on < now.date()).order_by(Course.id)
    return list(db.scalars(stmt))


def _send_overdue_notices(db: Session, now: datetime.datetime) -> int:
    """Notify the borrowers of overdue reserve loans that were not notified yet. Returns the number of notices."""
    notices = 0
    overdue = db.scalars(
        sa.select(ReserveLoan).where(overdue_clause(now)).order_by(ReserveLoan.due_at, ReserveLoan.id)
    ).all()
    for loan in overdue:
        if reserve_overdue_notice_sent(db, loan.id):
            continue
        title, code = loan_labels(db, loan)
        notify_course(
            db,
            now,
            loan.member_id,
            "reserve_overdue",
            f'Your reserve loan of "{title}" for {code} was due at {format_datetime(loan.due_at)} and is overdue.',
            course_id=loan.course_id,
            reserve_loan_id=loan.id,
        )
        notices += 1
    return notices


def _close_ended_courses(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]
) -> tuple[int, int, int]:
    """Close the ended courses without open loans. Returns ``(closed, released copies, pending)``."""
    closed = released = pending = 0
    for course in _ended_active_courses(db, now):
        if open_loan_ids(db, ReserveLoan.course_id == course.id):
            pending += 1
            continue
        released += finish_close(db, now, actor, holidays, course)
        closed += 1
    return closed, released, pending


def process(db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]) -> ProcessOut:
    notices = _send_overdue_notices(db, now)
    closed, released, pending = _close_ended_courses(db, now, actor, holidays)
    audit(
        db,
        now,
        actor.id,
        "course_reserves_processed",
        "course",
        None,
        {
            "overdue_notices": notices,
            "closed_courses": closed,
            "released_copies": released,
            "pending_courses": pending,
        },
    )
    return ProcessOut(overdue_notices=notices, closed_courses=closed, released_copies=released, pending_courses=pending)
