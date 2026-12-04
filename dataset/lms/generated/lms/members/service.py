"""Business logic of module 3: members (LIB-MEM-01 to LIB-MEM-13).

Validation helpers live in ``lms.members.validation`` and the activity figures in
``lms.members.activity``; their public names are re-exported here for other modules.
"""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access import usage as access_usage
from lms.audit.service import changes, record
from lms.auth.models import User
from lms.auth.passwords import hash_password
from lms.branches.service import require_active_branch
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.core.text import normalize
from lms.courses import usage as course_usage
from lms.digital import process as digital_process
from lms.donations import usage as donation_usage
from lms.equipment import reservations as equipment_reservations
from lms.equipment import usage as equipment_usage
from lms.events import lifecycle as event_lifecycle
from lms.ill import requests as ill_requests
from lms.loans.models import Loan
from lms.members.activity import MemberActivity, borrowing_blockers, member_activity
from lms.members.models import Member
from lms.members.types import MEMBERSHIP_TYPES, initial_valid_until
from lms.members.validation import (
    check_unique_email,
    check_unique_university_id,
    type_field_problems,
    university_id_key,
)
from lms.messaging import usage as message_usage
from lms.notifications.service import notify_member_deactivated, notify_membership_renewed
from lms.printing import usage as printing_usage
from lms.programs import usage as program_usage
from lms.reservations import service as reservations
from lms.rooms import lifecycle as room_lifecycle
from lms.suggestions import usage as suggestion_usage

__all__ = [
    "MemberActivity",
    "activate_member",
    "borrowing_blockers",
    "deactivate_member",
    "get_member_or_404",
    "member_activity",
    "register_member",
    "renew_membership",
    "type_field_problems",
    "update_member",
]

# The member fields that PATCH may change (LIB-MEM-07).
_UPDATABLE_FIELDS = ("full_name", "email", "phone", "membership_type", "university_id", "home_branch_id")


def get_member_or_404(db: Session, member_id: int) -> Member:
    member = db.get(Member, member_id)
    if member is None:
        raise NotFound(f"Member {member_id} does not exist", details={"resource": "member", "id": member_id})
    return member


def _record_member_event(
    db: Session, now: datetime.datetime, actor: User, event: str, member: Member, details: dict[str, Any]
) -> None:
    record(db, at=now, event=event, actor_user_id=actor.id, entity_type="member", entity_id=member.id, details=details)


def _record_user_event(
    db: Session, now: datetime.datetime, actor: User, event: str, user: User, details: dict[str, Any]
) -> None:
    record(db, at=now, event=event, actor_user_id=actor.id, entity_type="user", entity_id=user.id, details=details)


# --- registration and update ------------------------------------------------


def register_member(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    full_name: str,
    email: str,
    phone: str | None,
    membership_type: str,
    university_id: str | None,
    home_branch_id: int,
    password: str,
) -> Member:
    """LIB-MEM-01 to LIB-MEM-05. The member and its user account are created in one transaction."""
    problems = type_field_problems(membership_type, phone, university_id)
    if problems:
        raise ValidationFailed(problems)
    require_active_branch(db, "home_branch_id", home_branch_id)
    check_unique_email(db, email)
    check_unique_university_id(db, university_id)

    today = now.date()
    user = User(
        email=email,
        email_key=normalize(email),
        full_name=full_name,
        role="member",
        password_hash=hash_password(password),
        is_active=True,
        failed_login_count=0,
        created_at=now,
    )
    db.add(user)
    db.flush()
    member = Member(
        full_name=full_name,
        email=email,
        phone=phone,
        membership_type=membership_type,
        university_id=university_id,
        university_id_key=university_id_key(university_id),
        home_branch_id=home_branch_id,
        status="active",
        membership_start=today,
        valid_until=initial_valid_until(membership_type, today),
        user_id=user.id,
        created_at=now,
    )
    db.add(member)
    db.flush()
    user.member_id = member.id
    _record_user_event(
        db,
        now,
        actor,
        "user_created",
        user,
        {"email": email, "full_name": full_name, "role": "member", "member_id": member.id},
    )
    _record_member_event(
        db,
        now,
        actor,
        "member_registered",
        member,
        {
            "member_no": member.member_no,
            "full_name": full_name,
            "email": email,
            "phone": phone,
            "membership_type": membership_type,
            "university_id": university_id,
            "home_branch_id": home_branch_id,
            "user_id": user.id,
            "valid_until": member.valid_until.isoformat(),
        },
    )
    return member


def _check_membership_type_change(db: Session, member: Member, new_type: str) -> None:
    """LIB-CRS-40: students may be enrolled and academics may instruct; no other type may."""
    if new_type != "student":
        enrolled_ids = course_usage.enrolled_course_ids(db, member.id)
        if enrolled_ids:
            raise Conflict(
                "The member is enrolled in courses",
                code="MEMBER_HAS_ENROLLMENTS",
                details={"course_ids": enrolled_ids},
            )
    if new_type != "academic":
        _check_no_instructed_courses(db, member)


def _check_no_instructed_courses(db: Session, member: Member) -> None:
    course_ids = course_usage.instructed_course_ids(db, member.id)
    if course_ids:
        raise Conflict(
            "The member is the instructor of courses",
            code="INSTRUCTOR_HAS_COURSES",
            details={"course_ids": course_ids},
        )


def update_member(db: Session, now: datetime.datetime, actor: User, member: Member, fields: dict[str, Any]) -> Member:
    """LIB-MEM-07, LIB-MEM-08. ``fields`` holds only the fields present in the request."""
    if "home_branch_id" in fields:
        require_active_branch(db, "home_branch_id", fields["home_branch_id"])

    new = {name: fields.get(name, getattr(member, name)) for name in _UPDATABLE_FIELDS}
    old_type = member.membership_type
    became_guest = new["membership_type"] == "guest" and old_type != "guest"
    if became_guest:
        new["university_id"] = None  # LIB-MEM-08
    problems = type_field_problems(new["membership_type"], new["phone"], new["university_id"])
    if problems:
        raise Conflict("The resulting member data is invalid", code="MEMBER_FIELDS_INVALID", details={"fields": problems})

    user = db.get(User, member.user_id)
    assert user is not None
    if new["email"] != member.email:
        check_unique_email(db, new["email"], own_user_id=user.id)
    if new["university_id"] != member.university_id:
        check_unique_university_id(db, new["university_id"], own_member_id=member.id)
    if new["membership_type"] != old_type:
        _check_membership_type_change(db, member, new["membership_type"])

    diff = changes({name: getattr(member, name) for name in new}, new)
    for name, value in new.items():
        setattr(member, name, value)
    member.university_id_key = university_id_key(member.university_id)

    account = changes(
        {"email": user.email, "full_name": user.full_name},
        {"email": new["email"], "full_name": new["full_name"]},
    )
    if account:
        user.email = new["email"]
        user.email_key = normalize(new["email"])
        user.full_name = new["full_name"]
        _record_user_event(db, now, actor, "user_updated", user, account)
    if diff:
        _record_member_event(db, now, actor, "member_updated", member, diff)
    if became_guest:
        room_lifecycle.on_member_became_guest(db, now, actor.id, member.id)  # LIB-ROOM-38
    return member


# --- membership lifecycle ---------------------------------------------------


def renew_membership(db: Session, now: datetime.datetime, actor: User, member: Member) -> Member:
    """LIB-MEM-09."""
    today = now.date()
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    old_valid_until = member.valid_until
    if member.valid_until >= today:
        member.valid_until += datetime.timedelta(days=MEMBERSHIP_TYPES[member.membership_type].validity_days)
    else:
        member.valid_until = initial_valid_until(member.membership_type, today)
    _record_member_event(
        db,
        now,
        actor,
        "membership_renewed",
        member,
        {"valid_until": {"old": old_valid_until.isoformat(), "new": member.valid_until.isoformat()}},
    )
    access_usage.on_membership_renewed(db, member.id, member.valid_until)  # LIB-ACC-07
    notify_membership_renewed(db, now, member.id, member.valid_until)
    return member


def _check_can_deactivate(db: Session, member: Member) -> None:
    """LIB-MEM-10: the conditions that forbid deactivation, checked in a fixed order."""
    if db.scalar(sa.select(Loan.id).where(Loan.member_id == member.id, Loan.status == "open").limit(1)) is not None:
        raise Conflict("The member has open loans", code="MEMBER_HAS_OPEN_LOANS")
    if equipment_usage.has_open_loan(db, member.id):  # LIB-EQ-35
        raise Conflict("The member has open equipment loans", code="MEMBER_HAS_OPEN_LOANS")
    if ill_requests.has_open_receipt(db, member.id):  # LIB-ILL-32
        raise Conflict("The member has open interlibrary loans", code="MEMBER_HAS_OPEN_LOANS")
    if course_usage.has_open_loan(db, member.id):  # LIB-CRS-39
        raise Conflict("The member has open reserve loans", code="MEMBER_HAS_OPEN_LOANS")
    _check_no_instructed_courses(db, member)  # LIB-CRS-39
    if room_lifecycle.is_in_checked_in_room(db, member.id):
        raise Conflict("The member is in a study room", code="MEMBER_IN_ROOM")


def _release_member_resources(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], member: Member
) -> None:
    """Cancel or close everything other modules hold for a member who has just become passive."""
    reservations.cancel_for_deactivation(db, now, actor, holidays, member)
    room_lifecycle.on_member_deactivated(db, now, actor.id, member.id)
    equipment_reservations.cancel_for_deactivation(db, now, actor.id, member.id)  # LIB-EQ-35
    digital_process.on_member_deactivated(db, now, actor.id, member.id)  # LIB-DIG-37
    ill_requests.cancel_for_deactivation(db, now, actor, member.id)  # LIB-ILL-32
    event_lifecycle.on_member_deactivated(db, now, actor, member.id)  # LIB-EVT-40
    course_usage.on_member_deactivated(db, now, actor.id, member.id)  # LIB-CRS-39
    donation_usage.on_member_deactivated(db, now, actor.id, member.id)  # LIB-DON-37
    suggestion_usage.on_member_deactivated(db, now, actor.id, member.id)  # LIB-SUG-36
    program_usage.on_member_deactivated(db, now, actor.id, member.id)  # LIB-RDP-38
    message_usage.on_member_deactivated(db, now, actor.id, member.id)  # LIB-MSG-32
    access_usage.on_member_deactivated(db, now, member.id)  # LIB-ACC-36
    printing_usage.on_member_deactivated(db, now, actor.id, member.id)  # LIB-PRT-35


def deactivate_member(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], member: Member
) -> Member:
    """LIB-MEM-10."""
    if member.status == "passive":
        raise Conflict("The member is already passive", code="MEMBER_PASSIVE")
    _check_can_deactivate(db, member)
    member.status = "passive"
    _record_member_event(db, now, actor, "member_deactivated", member, {"status": {"old": "active", "new": "passive"}})
    notify_member_deactivated(db, now, member.id)
    _release_member_resources(db, now, actor, holidays, member)
    return member


def activate_member(db: Session, now: datetime.datetime, actor: User, member: Member) -> Member:
    """LIB-MEM-11."""
    if member.status == "active":
        raise Conflict("The member is already active", code="MEMBER_ALREADY_ACTIVE")
    member.status = "active"
    _record_member_event(db, now, actor, "member_activated", member, {"status": {"old": "passive", "new": "active"}})
    return member
