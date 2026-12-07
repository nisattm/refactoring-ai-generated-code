"""Lookups of module 21 used by other modules (members, branches) and the course reserves report (LIB-CRS-46).

Imports only models and the audit log, so that the other modules can use it without import cycles."""

from __future__ import annotations

import datetime
from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.catalog.models import Copy
from lms.core.money import ZERO, format_amount
from lms.courses import accrual
from lms.courses.common import audit
from lms.courses.models import (
    COURSE_DRAFT,
    DROPPED,
    ENROLLED,
    ITEM_REMOVED,
    LOAN_RETURNED,
    OPEN_COURSE_STATUSES,
    Course,
    Enrollment,
    ReadingListItem,
    ReserveLoan,
)
from lms.courses.queries import count_enrolled
from lms.courses.rules import LATE_GRACE_MINUTES, at_local
from lms.courses.schemas import CourseReportOut, CourseReservesSummaryOut
from lms.fines.models import Fee


def has_open_loan(db: Session, member_id: int) -> bool:
    """LIB-CRS-39: the member has an open reserve loan."""
    return accrual.count_open(db, member_id) > 0


def _instructed_courses_where(member_id: int) -> sa.ColumnElement[bool]:
    return sa.and_(Course.instructor_id == member_id, Course.status.in_(OPEN_COURSE_STATUSES))


def _enrolled_courses_where(member_id: int) -> sa.ColumnElement[bool]:
    return sa.and_(
        Enrollment.member_id == member_id,
        Enrollment.status == ENROLLED,
        Course.status.in_(OPEN_COURSE_STATUSES),
    )


def instructed_course_ids(db: Session, member_id: int) -> list[int]:
    """Ids of the ``draft`` and ``active`` courses the member teaches (LIB-CRS-39, LIB-CRS-40)."""
    stmt = sa.select(Course.id).where(_instructed_courses_where(member_id)).order_by(Course.id)
    return list(db.scalars(stmt))


def count_instructed_courses(db: Session, member_id: int) -> int:
    """Number of the ``draft`` and ``active`` courses the member teaches."""
    stmt = sa.select(sa.func.count()).select_from(Course).where(_instructed_courses_where(member_id))
    return db.scalar(stmt) or 0


def enrolled_course_ids(db: Session, member_id: int) -> list[int]:
    """Ids of the ``draft`` and ``active`` courses in which the member is ``enrolled``."""
    stmt = (
        sa.select(Course.id)
        .join(Enrollment, Enrollment.course_id == Course.id)
        .where(_enrolled_courses_where(member_id))
        .order_by(Course.id)
    )
    return list(db.scalars(stmt))


def count_enrolled_courses(db: Session, member_id: int) -> int:
    """Number of the ``draft`` and ``active`` courses in which the member is ``enrolled``."""
    stmt = (
        sa.select(sa.func.count())
        .select_from(Course)
        .join(Enrollment, Enrollment.course_id == Course.id)
        .where(_enrolled_courses_where(member_id))
    )
    return db.scalar(stmt) or 0


def branch_has_open_courses(db: Session, branch_id: int) -> bool:
    """LIB-CRS-41."""
    stmt = sa.select(Course.id).where(Course.branch_id == branch_id, Course.status.in_(OPEN_COURSE_STATUSES)).limit(1)
    return db.scalar(stmt) is not None


def book_has_items(db: Session, book_id: int) -> bool:
    return db.scalar(sa.select(ReadingListItem.id).where(ReadingListItem.book_id == book_id).limit(1)) is not None


def drop_enrollment(
    db: Session, now: datetime.datetime, actor_user_id: int | None, enrollment: Enrollment, reason: str
) -> None:
    enrollment.status = DROPPED
    enrollment.dropped_at = now
    enrollment.drop_reason = reason
    audit(
        db,
        now,
        actor_user_id,
        "course_enrollment_dropped",
        "course_enrollment",
        enrollment.id,
        {"course_id": enrollment.course_id, "member_id": enrollment.member_id, "reason": reason},
    )


def on_member_deactivated(db: Session, now: datetime.datetime, actor_user_id: int | None, member_id: int) -> None:
    """LIB-CRS-39: the member's ``enrolled`` enrollments are dropped with reason ``member_deactivated``."""
    enrollments = db.scalars(
        sa.select(Enrollment)
        .where(Enrollment.member_id == member_id, Enrollment.status == ENROLLED)
        .order_by(Enrollment.id)
    ).all()
    for enrollment in enrollments:
        drop_enrollment(db, now, actor_user_id, enrollment, "member_deactivated")


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> CourseReservesSummaryOut:
    """LIB-CRS-38."""
    return CourseReservesSummaryOut(
        courses_enrolled=count_enrolled_courses(db, member_id),
        courses_teaching=count_instructed_courses(db, member_id),
        open_reserve_loans=accrual.count_open(db, member_id),
        overdue_reserve_loans=accrual.count_overdue(db, member_id, now),
    )


# --- report (LIB-CRS-46) ---------------------------------------------------------------------


def report_courses(
    first: datetime.date, last: datetime.date, *, branch_id: int | None = None
) -> sa.Select[tuple[Course]]:
    conditions = [Course.status != COURSE_DRAFT, Course.starts_on <= last, Course.ends_on >= first]
    if branch_id is not None:
        conditions.append(Course.branch_id == branch_id)
    return sa.select(Course).where(*conditions).order_by(Course.term, Course.code, Course.id)


def _unfilled_items(db: Session, items: Sequence[ReadingListItem]) -> int:
    """Number of items with fewer copies on reserve than wanted (one grouped query for all items)."""
    if not items:
        return 0
    stmt = (
        sa.select(Copy.reserve_item_id, sa.func.count())
        .where(Copy.reserve_item_id.in_([item.id for item in items]), Copy.status == "on_reserve")
        .group_by(Copy.reserve_item_id)
    )
    reserved = dict(db.execute(stmt).tuples().all())
    return sum(1 for item in items if reserved.get(item.id, 0) < item.copies_wanted)


def _loans_in_period(
    db: Session, course_id: int, first: datetime.date, last: datetime.date
) -> Sequence[ReserveLoan]:
    """The course's reserve loans lent from the start of ``first`` to the end of ``last`` (local time)."""
    start = at_local(first, datetime.time.min)
    end = at_local(last + datetime.timedelta(days=1), datetime.time.min)
    return db.scalars(
        sa.select(ReserveLoan).where(
            ReserveLoan.course_id == course_id, ReserveLoan.lent_at >= start, ReserveLoan.lent_at < end
        )
    ).all()


def _fees_charged(db: Session, loans: Sequence[ReserveLoan]) -> Decimal:
    """Sum of the fees of the loans that are not waived."""
    if not loans:
        return ZERO
    fees = db.scalars(sa.select(Fee).where(Fee.reserve_loan_id.in_([ln.id for ln in loans]), Fee.status != "waived"))
    return sum((f.amount for f in fees), ZERO)


def report_out(db: Session, course: Course, first: datetime.date, last: datetime.date) -> CourseReportOut:
    items = db.scalars(
        sa.select(ReadingListItem).where(ReadingListItem.course_id == course.id, ReadingListItem.status != ITEM_REMOVED)
    ).all()
    loans = _loans_in_period(db, course.id, first, last)
    late_returns = sum(
        1
        for ln in loans
        if ln.status == LOAN_RETURNED and ln.late_minutes is not None and ln.late_minutes > LATE_GRACE_MINUTES
    )
    return CourseReportOut(
        course_id=course.id,
        code=course.code,
        title=course.title,
        term=course.term,
        status=course.status,
        enrolled=count_enrolled(db, course.id),
        items=len(items),
        items_unfilled=_unfilled_items(db, items),
        loans=len(loans),
        borrowers=len({ln.member_id for ln in loans}),
        late_returns=late_returns,
        fees_charged=format_amount(_fees_charged(db, loans)),
    )
