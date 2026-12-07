"""Business logic of module 3: members (LIB-MEM-01 to LIB-MEM-13)."""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Callable, Container
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access import usage as access_usage
from lms.audit.service import changes, record
from lms.auth.models import User
from lms.auth.passwords import hash_password
from lms.branches.service import require_active_branch
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.core.money import ZERO
from lms.core.text import normalize
from lms.courses import usage as course_usage
from lms.courses.accrual import count_overdue as count_overdue_reserve
from lms.digital import process as digital_process
from lms.donations import usage as donation_usage
from lms.equipment import reservations as equipment_reservations
from lms.equipment import usage as equipment_usage
from lms.equipment.accrual import count_overdue as count_overdue_equipment
from lms.events import lifecycle as event_lifecycle
from lms.fines import service as fines
from lms.fines.schemas import BLOCKING_DEBT
from lms.ill import requests as ill_requests
from lms.ill.accrual import count_overdue as count_overdue_ill
from lms.loans.models import Loan
from lms.members.models import Member
from lms.members.types import MEMBERSHIP_TYPES, initial_valid_until
from lms.messaging import usage as message_usage
from lms.notifications.service import notify_member_deactivated, notify_membership_renewed
from lms.printing import usage as printing_usage
from lms.programs import usage as program_usage
from lms.reservations import service as reservations
from lms.rooms import lifecycle as room_lifecycle
from lms.suggestions import usage as suggestion_usage

_PROFILE_FIELDS = ("full_name", "email", "phone", "membership_type", "university_id", "home_branch_id")


def get_member_or_404(db: Session, member_id: int) -> Member:
    member = db.get(Member, member_id)
    if member is None:
        raise NotFound(f"Member {member_id} does not exist", details={"resource": "member", "id": member_id})
    return member


def type_field_problems(membership_type: str, phone: str | None, university_id: str | None) -> list[dict[str, str]]:
    """LIB-MEM-02: the fields that break the type-specific rules."""
    problems: list[dict[str, str]] = []
    if membership_type == "guest":
        if phone is None:
            problems.append({"field": "phone", "problem": "phone is required for guests"})
        if university_id is not None:
            problems.append({"field": "university_id", "problem": "university_id must be null for guests"})
    elif university_id is None:
        problems.append({"field": "university_id", "problem": "university_id is required for this membership type"})
    return problems


def _university_id_key(university_id: str | None) -> str | None:
    return normalize(university_id) if university_id is not None else None


def _check_unique_email(db: Session, email: str, *, own_user_id: int | None = None) -> None:
    stmt = sa.select(User.id).where(User.email_key == normalize(email))
    if own_user_id is not None:
        stmt = stmt.where(User.id != own_user_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A user with this e-mail address already exists", details={"field": "email"})


def _check_unique_university_id(db: Session, university_id: str | None, *, own_member_id: int | None = None) -> None:
    if university_id is None:
        return
    stmt = sa.select(Member.id).where(Member.university_id_key == normalize(university_id))
    if own_member_id is not None:
        stmt = stmt.where(Member.id != own_member_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A member with this university_id already exists", details={"field": "university_id"})


def _require_not_instructor(db: Session, member_id: int) -> None:
    """LIB-CRS-39, LIB-CRS-40: the member must not be the instructor of any course."""
    course_ids = course_usage.instructed_course_ids(db, member_id)
    if course_ids:
        raise Conflict(
            "The member is the instructor of courses",
            code="INSTRUCTOR_HAS_COURSES",
            details={"course_ids": course_ids},
        )


def _open_loans_query(member_id: int) -> sa.Select[tuple[Loan]]:
    return sa.select(Loan).where(Loan.member_id == member_id, Loan.status == "open")


def _record_member_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    member: Member,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="member",
        entity_id=member.id,
        details=details,
    )


def _record_user_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    user: User,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="user",
        entity_id=user.id,
        details=details,
    )


# --- registration and update ------------------------------------------------


def _create_user(db: Session, now: datetime.datetime, member_data: dict[str, Any], password: str) -> User:
    user = User(
        email=member_data["email"],
        email_key=normalize(member_data["email"]),
        full_name=member_data["full_name"],
        role="member",
        password_hash=hash_password(password),
        is_active=True,
        failed_login_count=0,
        created_at=now,
    )
    db.add(user)
    db.flush()
    return user


def _create_member(db: Session, now: datetime.datetime, actor: User, user: User, member_data: dict[str, Any]) -> Member:
    today = now.date()
    membership_type = member_data["membership_type"]
    member = Member(
        full_name=member_data["full_name"],
        email=member_data["email"],
        phone=member_data["phone"],
        membership_type=membership_type,
        university_id=member_data["university_id"],
        university_id_key=_university_id_key(member_data["university_id"]),
        home_branch_id=member_data["home_branch_id"],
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
        {
            "email": member_data["email"],
            "full_name": member_data["full_name"],
            "role": "member",
            "member_id": member.id,
        },
    )
    _record_member_event(
        db,
        now,
        actor,
        "member_registered",
        member,
        {
            "member_no": member.member_no,
            "full_name": member_data["full_name"],
            "email": member_data["email"],
            "phone": member_data["phone"],
            "membership_type": membership_type,
            "university_id": member_data["university_id"],
            "home_branch_id": member_data["home_branch_id"],
            "user_id": user.id,
            "valid_until": member.valid_until.isoformat(),
        },
    )
    return member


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
    _check_unique_email(db, email)
    _check_unique_university_id(db, university_id)

    member_data = {
        "full_name": full_name,
        "email": email,
        "phone": phone,
        "membership_type": membership_type,
        "university_id": university_id,
        "home_branch_id": home_branch_id,
    }
    user = _create_user(db, now, member_data, password)
    return _create_member(db, now, actor, user, member_data)


def _resolve_new_values(member: Member, fields: dict[str, Any]) -> dict[str, Any]:
    """LIB-MEM-07, LIB-MEM-08: the profile the member would have after applying ``fields``."""
    new = {name: fields.get(name, getattr(member, name)) for name in _PROFILE_FIELDS}
    if new["membership_type"] == "guest" and member.membership_type != "guest":
        new["university_id"] = None  # LIB-MEM-08
    problems = type_field_problems(new["membership_type"], new["phone"], new["university_id"])
    if problems:
        raise Conflict("The resulting member data is invalid", code="MEMBER_FIELDS_INVALID", details={"fields": problems})
    return new


def _check_membership_type_change(db: Session, member: Member, new_type: str) -> None:
    """LIB-CRS-40: a member with course enrolments or courses may not change to an unsuitable type."""
    if new_type == member.membership_type:
        return
    if new_type != "student":
        enrolled_ids = course_usage.enrolled_course_ids(db, member.id)
        if enrolled_ids:
            raise Conflict(
                "The member is enrolled in courses",
                code="MEMBER_HAS_ENROLLMENTS",
                details={"course_ids": enrolled_ids},
            )
    if new_type != "academic":
        _require_not_instructor(db, member.id)


def _sync_user_account(
    db: Session, now: datetime.datetime, actor: User, user: User, new: dict[str, Any]
) -> None:
    """Copy the e-mail address and name to the user account and audit the change."""
    account = changes(
        {"email": user.email, "full_name": user.full_name}, {"email": new["email"], "full_name": new["full_name"]}
    )
    if account:
        user.email = new["email"]
        user.email_key = normalize(new["email"])
        user.full_name = new["full_name"]
        _record_user_event(db, now, actor, "user_updated", user, account)


def update_member(db: Session, now: datetime.datetime, actor: User, member: Member, fields: dict[str, Any]) -> Member:
    """LIB-MEM-07, LIB-MEM-08. ``fields`` holds only the fields present in the request."""
    if "home_branch_id" in fields:
        require_active_branch(db, "home_branch_id", fields["home_branch_id"])

    new = _resolve_new_values(member, fields)

    user = db.get(User, member.user_id)
    assert user is not None
    if new["email"] != member.email:
        _check_unique_email(db, new["email"], own_user_id=user.id)
    if new["university_id"] != member.university_id:
        _check_unique_university_id(db, new["university_id"], own_member_id=member.id)

    old_type = member.membership_type
    _check_membership_type_change(db, member, new["membership_type"])

    diff = changes({name: getattr(member, name) for name in new}, new)
    for name, value in new.items():
        setattr(member, name, value)
    member.university_id_key = _university_id_key(member.university_id)

    _sync_user_account(db, now, actor, user, new)
    if diff:
        _record_member_event(db, now, actor, "member_updated", member, diff)
    if new["membership_type"] == "guest" and old_type != "guest":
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


# Each entry: (does the member have such an open item?, message of the conflict). Checked in order.
_OPEN_LOAN_CHECKS: tuple[tuple[Callable[[Session, int], bool], str], ...] = (
    (
        lambda db, member_id: db.scalar(_open_loans_query(member_id).limit(1)) is not None,
        "The member has open loans",
    ),
    (lambda db, member_id: equipment_usage.has_open_loan(db, member_id), "The member has open equipment loans"),  # LIB-EQ-35
    (
        lambda db, member_id: ill_requests.has_open_receipt(db, member_id),  # LIB-ILL-32
        "The member has open interlibrary loans",
    ),
    (lambda db, member_id: course_usage.has_open_loan(db, member_id), "The member has open reserve loans"),  # LIB-CRS-39
)


def _require_no_open_loans(db: Session, member_id: int) -> None:
    for has_open, message in _OPEN_LOAN_CHECKS:
        if has_open(db, member_id):
            raise Conflict(message, code="MEMBER_HAS_OPEN_LOANS")


def _require_not_in_room(db: Session, member_id: int) -> None:
    if room_lifecycle.is_in_checked_in_room(db, member_id):
        raise Conflict("The member is in a study room", code="MEMBER_IN_ROOM")


def _cascade_deactivation(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], member: Member
) -> None:
    """Notify the member and let the other modules react, in a fixed order."""
    notify_member_deactivated(db, now, member.id)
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
    _require_no_open_loans(db, member.id)
    _require_not_instructor(db, member.id)  # LIB-CRS-39
    _require_not_in_room(db, member.id)
    member.status = "passive"
    _record_member_event(db, now, actor, "member_deactivated", member, {"status": {"old": "active", "new": "passive"}})
    _cascade_deactivation(db, now, actor, holidays, member)
    return member


def activate_member(db: Session, now: datetime.datetime, actor: User, member: Member) -> Member:
    """LIB-MEM-11."""
    if member.status == "active":
        raise Conflict("The member is already active", code="MEMBER_ALREADY_ACTIVE")
    member.status = "active"
    _record_member_event(db, now, actor, "member_activated", member, {"status": {"old": "passive", "new": "active"}})
    return member


# --- summary ----------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class MemberActivity:
    """Loan, reservation and fee figures of a member, supplied by modules 5 to 7."""

    open_loans: int = 0
    overdue_loans: int = 0
    overdue_equipment_loans: int = 0
    overdue_ill_requests: int = 0
    overdue_reserve_loans: int = 0
    active_reservations: int = 0
    outstanding_fees: Decimal = ZERO
    accrued_late_fees: Decimal = ZERO

    @property
    def has_overdue(self) -> bool:
        """LIB-EQ-14, LIB-ILL-34, LIB-CRS-37: anything overdue, in any kind of loan."""
        return any(
            count > 0
            for count in (
                self.overdue_loans,
                self.overdue_equipment_loans,
                self.overdue_ill_requests,
                self.overdue_reserve_loans,
            )
        )


def member_activity(
    db: Session, member: Member, now: datetime.datetime, holidays: Container[datetime.date]
) -> MemberActivity:
    today = now.date()
    open_loans = db.scalars(_open_loans_query(member.id)).all()
    return MemberActivity(
        open_loans=len(open_loans),
        overdue_loans=sum(1 for loan in open_loans if today > loan.due_date),
        overdue_equipment_loans=count_overdue_equipment(db, member.id, now),
        overdue_ill_requests=count_overdue_ill(db, member.id, today),
        overdue_reserve_loans=count_overdue_reserve(db, member.id, now),
        active_reservations=reservations.count_active(db, member.id),
        outstanding_fees=fines.outstanding_fees(db, member.id),
        accrued_late_fees=fines.accrued_late_fees(db, member.id, now, holidays),
    )


def borrowing_blockers(member: Member, activity: MemberActivity, today: datetime.date) -> list[str]:
    """LIB-MEM-12: the codes of LIB-LOAN-05 steps 1 to 5 that currently apply, in order."""
    reasons: list[str] = []
    if member.status == "passive":
        reasons.append("MEMBER_PASSIVE")
    if today > member.valid_until:
        reasons.append("MEMBERSHIP_EXPIRED")
    if activity.has_overdue:
        reasons.append("MEMBER_HAS_OVERDUE")
    if activity.outstanding_fees + activity.accrued_late_fees >= BLOCKING_DEBT:
        reasons.append("MEMBER_BLOCKED_BY_DEBT")
    if activity.open_loans >= MEMBERSHIP_TYPES[member.membership_type].loan_limit:
        reasons.append("LOAN_LIMIT_REACHED")
    return reasons
