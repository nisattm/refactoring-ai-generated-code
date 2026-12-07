"""Enrollment in courses (LIB-CRS-08 to LIB-CRS-11)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.courses.common import audit, error, get_or_404, require_course_not_closed
from lms.courses.models import ENROLLED, Course, Enrollment, ReserveLoan
from lms.courses.queries import count_enrolled, is_enrolled, open_loan_ids
from lms.courses.schemas import EnrollmentOut, EnrollResultOut, SkippedOut, enrollment_out
from lms.courses.usage import drop_enrollment
from lms.members.models import Member
from lms.notifications.service import notify_course


def get_enrollment_or_404(db: Session, enrollment_id: int) -> Enrollment:
    return get_or_404(db, Enrollment, enrollment_id, "Enrollment", "enrollment")


def _skip_reason(db: Session, course: Course, member: Member, today: datetime.date) -> str | None:
    """Why the member cannot be enrolled (in the order of LIB-CRS-08), or ``None``."""
    if member.membership_type != "student":
        return "NOT_A_STUDENT"
    if member.status == "passive":
        return "MEMBER_PASSIVE"
    if member.valid_until < today:
        return "MEMBERSHIP_EXPIRED"
    if is_enrolled(db, course.id, member.id):
        return "ALREADY_ENROLLED"
    if count_enrolled(db, course.id) >= course.enrollment_limit:
        return "ENROLLMENT_FULL"
    return None


def _enroll_one(db: Session, now: datetime.datetime, actor: User, course: Course, member: Member) -> None:
    """Create the enrollment of the member, write the audit entry and notify the member."""
    enrollment = Enrollment(course_id=course.id, member_id=member.id, status=ENROLLED, enrolled_at=now)
    db.add(enrollment)
    db.flush()
    audit(
        db,
        now,
        actor.id,
        "course_enrollment_created",
        "course_enrollment",
        enrollment.id,
        {"course_id": course.id, "member_id": member.id},
    )
    notify_course(
        db,
        now,
        member.id,
        "course_enrolled",
        f"You were enrolled in the course {course.code} ({course.title}).",
        course_id=course.id,
    )


def enroll(
    db: Session, now: datetime.datetime, actor: User, course: Course, member_ids: list[int]
) -> EnrollResultOut:
    """LIB-CRS-08."""
    require_course_not_closed(course)
    today = now.date()
    enrolled: list[int] = []
    skipped: list[SkippedOut] = []
    for member_id in member_ids:
        member = db.get(Member, member_id)
        if member is None:
            skipped.append(SkippedOut(member_id=member_id, error_code="NOT_FOUND"))
            continue
        reason = _skip_reason(db, course, member, today)
        if reason is not None:
            skipped.append(SkippedOut(member_id=member_id, error_code=reason))
            continue
        _enroll_one(db, now, actor, course, member)
        enrolled.append(member_id)
    return EnrollResultOut(enrolled=enrolled, skipped=skipped)


def drop(db: Session, now: datetime.datetime, actor: User, enrollment: Enrollment) -> Enrollment:
    """LIB-CRS-10."""
    if enrollment.status != ENROLLED:
        raise error("ENROLLMENT_NOT_ACTIVE", "The enrollment is not active", status=enrollment.status)
    loan_ids = open_loan_ids(
        db, ReserveLoan.course_id == enrollment.course_id, ReserveLoan.member_id == enrollment.member_id
    )
    if loan_ids:
        raise error("MEMBER_HAS_RESERVE_LOANS", "The member has open reserve loans of the course", loan_ids=loan_ids)
    drop_enrollment(db, now, actor.id, enrollment, "staff_request")
    return enrollment


def to_enrollment_out(db: Session, enrollment: Enrollment) -> EnrollmentOut:
    member = db.get(Member, enrollment.member_id)
    assert member is not None
    return enrollment_out(enrollment, member.member_no, member.full_name)


def enrollment_list_stmt(course_id: int, status: str | None) -> sa.Select[tuple[Enrollment]]:
    conditions = [Enrollment.course_id == course_id]
    if status is not None:
        conditions.append(Enrollment.status == status)
    return sa.select(Enrollment).where(*conditions).order_by(Enrollment.enrolled_at, Enrollment.id)
