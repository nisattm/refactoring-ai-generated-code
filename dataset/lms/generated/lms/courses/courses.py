"""Courses and enrollments (LIB-CRS-01 to LIB-CRS-11)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.core.errors import Conflict, ValidationFailed
from lms.core.text import normalize
from lms.courses.common import audit, error, get_or_404, require_course_not_closed
from lms.courses.enrollment import (  # noqa: F401  (re-exported: ``lms.api.courses`` uses them from here)
    drop,
    enroll,
    enrollment_list_stmt,
    get_enrollment_or_404,
    to_enrollment_out,
)
from lms.courses.models import (
    COURSE_ACTIVE,
    COURSE_CLOSED,
    COURSE_DRAFT,
    ENROLLED,
    OPEN_COURSE_STATUSES,
    Course,
    Enrollment,
    ReserveLoan,
)
from lms.courses.queries import (
    count_enrolled,
    count_items,
    count_reserved_for_course,
    enrolled_member_ids,
    is_enrolled,
    open_loan_ids,
)
from lms.courses.reserve import take_all_off_reserve
from lms.courses.schemas import CourseOut, check_span, course_out
from lms.members.models import Member
from lms.notifications.service import notify_course


def get_course_or_404(db: Session, course_id: int) -> Course:
    return get_or_404(db, Course, course_id, "Course", "course")


# --- representation and visibility ------------------------------------------------------------


def to_out(db: Session, course: Course) -> CourseOut:
    return course_out(
        course,
        enrolled=count_enrolled(db, course.id),
        items=count_items(db, course.id),
        copies_on_reserve=count_reserved_for_course(db, course.id),
    )


def member_role(db: Session, course: Course, member_id: int | None) -> str | None:
    """``"instructor"``, ``"student"`` or ``None`` when the member may not see the course (LIB-CRS-05)."""
    if member_id is None:
        return None
    if course.instructor_id == member_id:
        return "instructor"
    return "student" if is_enrolled(db, course.id, member_id) else None


def _visible_to_member(member_id: int | None) -> sa.ColumnElement[bool]:
    enrolled = sa.select(Enrollment.course_id).where(
        Enrollment.member_id == member_id, Enrollment.status == ENROLLED
    )
    return sa.or_(Course.instructor_id == member_id, Course.id.in_(enrolled))


def course_list_stmt(
    *,
    member_id: int | None = None,
    only_member: bool = False,
    term: str | None = None,
    branch_id: int | None = None,
    instructor_id: int | None = None,
    status: str | None = None,
) -> sa.Select[tuple[Course]]:
    """LIB-CRS-05 (``q`` is applied by the caller). With ``only_member`` the courses are limited to those the
    member is enrolled in or teaches."""
    conditions: list[sa.ColumnElement[bool]] = []
    if only_member:
        conditions.append(_visible_to_member(member_id))
    if term is not None:
        conditions.append(Course.term == term)
    if branch_id is not None:
        conditions.append(Course.branch_id == branch_id)
    if instructor_id is not None:
        conditions.append(Course.instructor_id == instructor_id)
    if status is not None:
        conditions.append(Course.status == status)
    return sa.select(Course).where(*conditions).order_by(Course.term, Course.code, Course.id)


def matches_query(course: Course, q: str) -> bool:
    needle = normalize(q.strip())
    return not needle or needle in normalize(course.code) or needle in normalize(course.title)


# --- LIB-CRS-02 ---------------------------------------------------------------------------------


def check_course(
    db: Session, branch: Branch, instructor: Member, code: str, term: str, *, exclude_id: int | None = None
) -> None:
    """The three checks of LIB-CRS-02, in order."""
    if not branch.is_active:
        raise error("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", field="branch_id", id=branch.id)
    if instructor.status == "passive" or instructor.membership_type != "academic":
        raise error(
            "INSTRUCTOR_NOT_ACADEMIC",
            "The instructor must be an active academic member",
            field="instructor_id",
            id=instructor.id,
        )
    stmt = sa.select(Course.id).where(Course.code == code, Course.term == term)
    if exclude_id is not None:
        stmt = stmt.where(Course.id != exclude_id)
    if db.scalar(stmt.limit(1)) is not None:
        raise Conflict("A course with this code and term already exists", details={"field": "code"})


def _course_details(course: Course) -> dict[str, Any]:
    return {
        "code": course.code,
        "title": course.title,
        "term": course.term,
        "instructor_id": course.instructor_id,
        "branch_id": course.branch_id,
        "starts_on": course.starts_on.isoformat(),
        "ends_on": course.ends_on.isoformat(),
        "enrollment_limit": course.enrollment_limit,
    }


# --- LIB-CRS-01 ---------------------------------------------------------------------------------


def _creation_problems(
    db: Session, now: datetime.datetime, fields: dict[str, Any]
) -> tuple[list[dict[str, str]], Member | None, Branch | None]:
    """The validation problems of a new course (in the order ``ends_on``, ``instructor_id``, ``branch_id``) and the
    instructor and branch that were found."""
    problems: list[dict[str, str]] = []
    if fields["ends_on"] < now.date():
        problems.append({"field": "ends_on", "problem": "ends_on must not be before today"})
    instructor = db.get(Member, fields["instructor_id"])
    if instructor is None:
        problems.append({"field": "instructor_id", "problem": f"member {fields['instructor_id']} does not exist"})
    branch = db.get(Branch, fields["branch_id"])
    if branch is None:
        problems.append({"field": "branch_id", "problem": f"branch {fields['branch_id']} does not exist"})
    return problems, instructor, branch


def create_course(db: Session, now: datetime.datetime, actor: User, fields: dict[str, Any]) -> Course:
    problems, instructor, branch = _creation_problems(db, now, fields)
    if problems or instructor is None or branch is None:
        raise ValidationFailed(problems)
    check_course(db, branch, instructor, fields["code"], fields["term"])
    course = Course(**fields, status=COURSE_DRAFT, created_at=now)
    db.add(course)
    db.flush()
    audit(db, now, actor.id, "course_created", "course", course.id, _course_details(course))
    return course


# --- LIB-CRS-03 ---------------------------------------------------------------------------------


def _check_update(db: Session, course: Course, fields: dict[str, Any]) -> None:
    """The checks of LIB-CRS-03, in order: instructor exists, span, course not closed, LIB-CRS-02, enrollment limit."""
    if "instructor_id" in fields and db.get(Member, fields["instructor_id"]) is None:
        raise ValidationFailed.single("instructor_id", f"member {fields['instructor_id']} does not exist")
    if "starts_on" in fields or "ends_on" in fields:
        problem = check_span(fields.get("starts_on", course.starts_on), fields.get("ends_on", course.ends_on))
        if problem is not None:
            raise ValidationFailed.single("ends_on", problem)
    require_course_not_closed(course)
    branch = db.get(Branch, course.branch_id)
    instructor = db.get(Member, fields.get("instructor_id", course.instructor_id))
    assert branch is not None and instructor is not None
    check_course(db, branch, instructor, course.code, course.term, exclude_id=course.id)
    limit = fields.get("enrollment_limit")
    if limit is not None:
        enrolled = count_enrolled(db, course.id)
        if limit < enrolled:
            raise error(
                "ENROLLMENT_LIMIT_BELOW_ENROLLED",
                "The limit is below the number of enrolled members",
                enrolled=enrolled,
            )


def update_course(db: Session, now: datetime.datetime, actor: User, course: Course, fields: dict[str, Any]) -> Course:
    _check_update(db, course, fields)
    old = _course_details(course)
    for name, value in fields.items():
        setattr(course, name, value)
    audit(db, now, actor.id, "course_updated", "course", course.id, changes(old, _course_details(course)))
    return course


# --- LIB-CRS-04 ---------------------------------------------------------------------------------


def activate_course(db: Session, now: datetime.datetime, actor: User, course: Course) -> Course:
    if course.status != COURSE_DRAFT:
        raise error("INVALID_COURSE_STATUS", "The course is not a draft", status=course.status)
    if course.ends_on < now.date():
        raise error("COURSE_ENDED", "The course has already ended", ends_on=course.ends_on.isoformat())
    if count_items(db, course.id) == 0:
        raise error("COURSE_READING_LIST_EMPTY", "The course has no reading list items")
    course.status = COURSE_ACTIVE
    course.activated_at = now
    audit(db, now, actor.id, "course_activated", "course", course.id, {"code": course.code})
    for member_id in enrolled_member_ids(db, course.id):
        notify_course(
            db,
            now,
            member_id,
            "course_activated",
            f"The course {course.code} ({course.title}) is now active.",
            course_id=course.id,
        )
    return course


# --- LIB-CRS-06 ---------------------------------------------------------------------------------


def close_course(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], course: Course
) -> int:
    """LIB-CRS-06. Returns the number of released copies."""
    if course.status not in OPEN_COURSE_STATUSES:
        raise error("INVALID_COURSE_STATUS", "The course is closed", status=course.status)
    loan_ids = open_loan_ids(db, ReserveLoan.course_id == course.id)
    if loan_ids:
        raise error("COURSE_HAS_OPEN_LOANS", "The course has open reserve loans", loan_ids=loan_ids)
    return finish_close(db, now, actor, holidays, course)


def finish_close(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], course: Course
) -> int:
    released = take_all_off_reserve(db, now, actor.id, holidays, Copy.reserve_course_id == course.id)
    course.status = COURSE_CLOSED
    course.closed_at = now
    audit(
        db,
        now,
        actor.id,
        "course_closed",
        "course",
        course.id,
        {"code": course.code, "released_copies": released},
    )
    return released
