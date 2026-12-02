"""Business logic of module 3: members (LIB-MEM-01 to LIB-MEM-13)."""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Container
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.auth.passwords import hash_password
from lms.branches.service import require_active_branch
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.core.money import ZERO
from lms.core.text import normalize
from lms.fines import service as fines
from lms.fines.schemas import BLOCKING_DEBT
from lms.loans.models import Loan
from lms.members.models import Member
from lms.members.types import get_membership_type, initial_valid_until
from lms.notifications.service import notify_member_deactivated, notify_membership_renewed
from lms.reservations import service as reservations

_MEMBER_DATA_FIELDS = ("full_name", "email", "phone", "membership_type", "university_id", "home_branch_id")


# --- loading ----------------------------------------------------------------


def get_member_or_404(db: Session, member_id: int) -> Member:
    member = db.get(Member, member_id)
    if member is None:
        raise NotFound(f"Member {member_id} does not exist", details={"resource": "member", "id": member_id})
    return member


def _get_member_user(db: Session, member: Member) -> User:
    """The user account of ``member``."""
    user = db.get(User, member.user_id)
    if user is None:
        raise NotFound(
            f"User {member.user_id} of member {member.id} does not exist",
            details={"resource": "user", "id": member.user_id},
        )
    return user


# --- audit helpers ----------------------------------------------------------


def _record_member_event(
    db: Session, now: datetime.datetime, actor: User, event: str, member_id: int, details: dict[str, Any]
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="member",
        entity_id=member_id,
        details=details,
    )


def _record_user_event(
    db: Session, now: datetime.datetime, actor: User, event: str, user_id: int, details: dict[str, Any]
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="user",
        entity_id=user_id,
        details=details,
    )


# --- validation helpers -----------------------------------------------------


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


def _university_id_key(value: str | None) -> str | None:
    """The uniqueness key of a university_id (LIB-COM-30); ``None`` for no university_id."""
    return normalize(value) if value is not None else None


def _check_unique_email(db: Session, email: str, *, own_user_id: int | None = None) -> None:
    stmt = sa.select(User.id).where(User.email_key == normalize(email))
    if own_user_id is not None:
        stmt = stmt.where(User.id != own_user_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A user with this e-mail address already exists", details={"field": "email"})


def _check_unique_university_id(db: Session, university_id: str | None, *, own_member_id: int | None = None) -> None:
    if university_id is None:
        return
    stmt = sa.select(Member.id).where(Member.university_id_key == _university_id_key(university_id))
    if own_member_id is not None:
        stmt = stmt.where(Member.id != own_member_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A member with this university_id already exists", details={"field": "university_id"})


# --- registration -----------------------------------------------------------


def _validate_registration(
    db: Session,
    *,
    email: str,
    phone: str | None,
    membership_type: str,
    university_id: str | None,
    home_branch_id: int,
) -> None:
    """LIB-MEM-02, LIB-MEM-05: type rules, active home branch and unique e-mail and university_id."""
    problems = type_field_problems(membership_type, phone, university_id)
    if problems:
        raise ValidationFailed(problems)
    require_active_branch(db, "home_branch_id", home_branch_id)
    _check_unique_email(db, email)
    _check_unique_university_id(db, university_id)


def _create_member_user(
    db: Session, now: datetime.datetime, *, full_name: str, email: str, password: str
) -> User:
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
    return user


def _create_member_record(
    db: Session,
    now: datetime.datetime,
    user: User,
    *,
    full_name: str,
    email: str,
    phone: str | None,
    membership_type: str,
    university_id: str | None,
    home_branch_id: int,
) -> Member:
    today = now.date()
    member = Member(
        full_name=full_name,
        email=email,
        phone=phone,
        membership_type=membership_type,
        university_id=university_id,
        university_id_key=_university_id_key(university_id),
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
    return member


def _record_registration_audit(db: Session, now: datetime.datetime, actor: User, user: User, member: Member) -> None:
    _record_user_event(
        db,
        now,
        actor,
        "user_created",
        user.id,
        {"email": user.email, "full_name": user.full_name, "role": "member", "member_id": member.id},
    )
    _record_member_event(
        db,
        now,
        actor,
        "member_registered",
        member.id,
        {
            "member_no": member.member_no,
            "full_name": member.full_name,
            "email": member.email,
            "phone": member.phone,
            "membership_type": member.membership_type,
            "university_id": member.university_id,
            "home_branch_id": member.home_branch_id,
            "user_id": user.id,
            "valid_until": member.valid_until.isoformat(),
        },
    )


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
    _validate_registration(
        db,
        email=email,
        phone=phone,
        membership_type=membership_type,
        university_id=university_id,
        home_branch_id=home_branch_id,
    )
    user = _create_member_user(db, now, full_name=full_name, email=email, password=password)
    member = _create_member_record(
        db,
        now,
        user,
        full_name=full_name,
        email=email,
        phone=phone,
        membership_type=membership_type,
        university_id=university_id,
        home_branch_id=home_branch_id,
    )
    _record_registration_audit(db, now, actor, user, member)
    return member


# --- update -----------------------------------------------------------------


def _merge_fields(member: Member, fields: dict[str, Any]) -> dict[str, Any]:
    """The member data after applying ``fields``, including the guest rule (LIB-MEM-07, LIB-MEM-08)."""
    new = {name: fields.get(name, getattr(member, name)) for name in _MEMBER_DATA_FIELDS}
    if new["membership_type"] == "guest" and member.membership_type != "guest":
        new["university_id"] = None  # LIB-MEM-08
    problems = type_field_problems(new["membership_type"], new["phone"], new["university_id"])
    if problems:
        raise Conflict("The resulting member data is invalid", code="MEMBER_FIELDS_INVALID", details={"fields": problems})
    return new


def _check_changed_uniques(db: Session, member: Member, user: User, new: dict[str, Any]) -> None:
    """Only values that change have to be unique."""
    if new["email"] != member.email:
        _check_unique_email(db, new["email"], own_user_id=user.id)
    if new["university_id"] != member.university_id:
        _check_unique_university_id(db, new["university_id"], own_member_id=member.id)


def _apply_account_changes(db: Session, now: datetime.datetime, actor: User, user: User, new: dict[str, Any]) -> None:
    """Mirror the e-mail address and the full name to the linked user account."""
    account = changes(
        {"email": user.email, "full_name": user.full_name}, {"email": new["email"], "full_name": new["full_name"]}
    )
    if not account:
        return
    user.email = new["email"]
    user.email_key = normalize(new["email"])
    user.full_name = new["full_name"]
    _record_user_event(db, now, actor, "user_updated", user.id, account)


def update_member(db: Session, now: datetime.datetime, actor: User, member: Member, fields: dict[str, Any]) -> Member:
    """LIB-MEM-07, LIB-MEM-08. ``fields`` holds only the fields present in the request."""
    if "home_branch_id" in fields:
        require_active_branch(db, "home_branch_id", fields["home_branch_id"])

    new = _merge_fields(member, fields)
    user = _get_member_user(db, member)
    _check_changed_uniques(db, member, user, new)

    diff = changes({name: getattr(member, name) for name in new}, new)
    for name, value in new.items():
        setattr(member, name, value)
    member.university_id_key = _university_id_key(member.university_id)

    _apply_account_changes(db, now, actor, user, new)
    if diff:
        _record_member_event(db, now, actor, "member_updated", member.id, diff)
    return member


# --- membership lifecycle ---------------------------------------------------


def renew_membership(db: Session, now: datetime.datetime, actor: User, member: Member) -> Member:
    """LIB-MEM-09."""
    today = now.date()
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    old_valid_until = member.valid_until
    if member.valid_until >= today:
        member.valid_until += datetime.timedelta(days=get_membership_type(member.membership_type).validity_days)
    else:
        member.valid_until = initial_valid_until(member.membership_type, today)
    _record_member_event(
        db,
        now,
        actor,
        "membership_renewed",
        member.id,
        {"valid_until": {"old": old_valid_until.isoformat(), "new": member.valid_until.isoformat()}},
    )
    notify_membership_renewed(db, now, member.id, member.valid_until)
    return member


def deactivate_member(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], member: Member
) -> Member:
    """LIB-MEM-10."""
    if member.status == "passive":
        raise Conflict("The member is already passive", code="MEMBER_PASSIVE")
    if db.scalar(sa.select(Loan.id).where(Loan.member_id == member.id, Loan.status == "open").limit(1)) is not None:
        raise Conflict("The member has open loans", code="MEMBER_HAS_OPEN_LOANS")
    member.status = "passive"
    _record_member_event(
        db, now, actor, "member_deactivated", member.id, {"status": {"old": "active", "new": "passive"}}
    )
    notify_member_deactivated(db, now, member.id)
    reservations.cancel_for_deactivation(db, now, actor, holidays, member)
    return member


def activate_member(db: Session, now: datetime.datetime, actor: User, member: Member) -> Member:
    """LIB-MEM-11."""
    if member.status == "active":
        raise Conflict("The member is already active", code="MEMBER_ALREADY_ACTIVE")
    member.status = "active"
    _record_member_event(db, now, actor, "member_activated", member.id, {"status": {"old": "passive", "new": "active"}})
    return member


# --- summary ----------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class MemberActivity:
    """Loan, reservation and fee figures of a member, as supplied by ``member_activity``.

    ``open_loans`` and ``overdue_loans`` are counted from the loans table in ``member_activity``;
    ``active_reservations`` comes from ``reservations.count_active``; ``outstanding_fees`` and
    ``accrued_late_fees`` come from ``fines.outstanding_fees`` and ``fines.accrued_late_fees``.
    The defaults (``0`` and ``ZERO``) are deliberate: a member without any activity has no loans,
    reservations or fees.
    """

    open_loans: int = 0
    overdue_loans: int = 0
    active_reservations: int = 0
    outstanding_fees: Decimal = ZERO
    accrued_late_fees: Decimal = ZERO


def _count_loans(db: Session, member: Member, today: datetime.date) -> tuple[int, int]:
    """The numbers of open and of overdue loans of ``member``, counted by the database."""
    overdue = sa.func.coalesce(sa.func.sum(sa.case((Loan.due_date < today, 1), else_=0)), 0)
    open_count, overdue_count = db.execute(
        sa.select(sa.func.count(Loan.id), overdue).where(Loan.member_id == member.id, Loan.status == "open")
    ).one()
    return int(open_count), int(overdue_count)


def member_activity(
    db: Session, member: Member, today: datetime.date, holidays: Container[datetime.date]
) -> MemberActivity:
    open_loans, overdue_loans = _count_loans(db, member, today)
    return MemberActivity(
        open_loans=open_loans,
        overdue_loans=overdue_loans,
        active_reservations=reservations.count_active(db, member.id),
        outstanding_fees=fines.outstanding_fees(db, member.id),
        accrued_late_fees=fines.accrued_late_fees(db, member.id, today, holidays),
    )


def borrowing_blockers(member: Member, activity: MemberActivity, today: datetime.date) -> list[str]:
    """LIB-MEM-12: the codes of LIB-LOAN-05 steps 1 to 5 that currently apply, in order."""
    checks = (
        ("MEMBER_PASSIVE", member.status == "passive"),
        ("MEMBERSHIP_EXPIRED", today > member.valid_until),
        ("MEMBER_HAS_OVERDUE", activity.overdue_loans > 0),
        ("MEMBER_BLOCKED_BY_DEBT", activity.outstanding_fees + activity.accrued_late_fees >= BLOCKING_DEBT),
        ("LOAN_LIMIT_REACHED", activity.open_loans >= get_membership_type(member.membership_type).loan_limit),
    )
    return [code for code, applies in checks if applies]
