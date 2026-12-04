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
from lms.auth.service import get_user_or_404
from lms.branches.service import require_active_branch
from lms.core.errors import Conflict, NotFound, ValidationFailed
from lms.core.money import ZERO
from lms.core.text import normalize
from lms.fines import service as fines
from lms.fines.schemas import BLOCKING_DEBT
from lms.loans.models import Loan
from lms.members.models import MEMBER_ROLE, STATUS_ACTIVE, STATUS_PASSIVE, Member
from lms.members.types import GUEST, MEMBERSHIP_TYPES, initial_valid_until, type_field_problems
from lms.notifications.service import notify_member_deactivated, notify_membership_renewed
from lms.reservations import service as reservations

# The member fields that ``update_member`` may change (LIB-MEM-07).
EDITABLE_FIELDS = ("full_name", "email", "phone", "membership_type", "university_id", "home_branch_id")


def get_member_or_404(db: Session, member_id: int) -> Member:
    member = db.get(Member, member_id)
    if member is None:
        raise NotFound(f"Member {member_id} does not exist", details={"resource": "member", "id": member_id})
    return member


def _university_key(university_id: str | None) -> str | None:
    """The uniqueness key of a university id (LIB-COM-30); ``None`` stays ``None``."""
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
    stmt = sa.select(Member.id).where(Member.university_id_key == _university_key(university_id))
    if own_member_id is not None:
        stmt = stmt.where(Member.id != own_member_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A member with this university_id already exists", details={"field": "university_id"})


def _record_member_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    member: Member,
    details: dict[str, Any],
) -> None:
    """Write an audit entry about ``member``."""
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
    db: Session, now: datetime.datetime, actor: User, event: str, user: User, details: dict[str, Any]
) -> None:
    """Write an audit entry about the user account ``user``."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="user",
        entity_id=user.id,
        details=details,
    )


def _open_loans(member_id: int) -> sa.Select[tuple[Loan]]:
    """The statement selecting the open loans of a member."""
    return sa.select(Loan).where(Loan.member_id == member_id, Loan.status == "open")


# --- registration -----------------------------------------------------------


def _create_member_user(db: Session, now: datetime.datetime, *, full_name: str, email: str, password: str) -> User:
    user = User(
        email=email,
        email_key=normalize(email),
        full_name=full_name,
        role=MEMBER_ROLE,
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
        university_id_key=_university_key(university_id),
        home_branch_id=home_branch_id,
        status=STATUS_ACTIVE,
        membership_start=today,
        valid_until=initial_valid_until(membership_type, today),
        user_id=user.id,
        created_at=now,
    )
    db.add(member)
    db.flush()
    user.member_id = member.id
    return member


def _record_registration(db: Session, now: datetime.datetime, actor: User, user: User, member: Member) -> None:
    _record_user_event(
        db,
        now,
        actor,
        "user_created",
        user,
        {"email": user.email, "full_name": user.full_name, "role": MEMBER_ROLE, "member_id": member.id},
    )
    _record_member_event(
        db,
        now,
        actor,
        "member_registered",
        member,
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
    problems = type_field_problems(membership_type, phone, university_id)
    if problems:
        raise ValidationFailed(problems)
    require_active_branch(db, "home_branch_id", home_branch_id)
    _check_unique_email(db, email)
    _check_unique_university_id(db, university_id)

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
    _record_registration(db, now, actor, user, member)
    return member


# --- update -----------------------------------------------------------------


def _resulting_values(member: Member, fields: dict[str, Any]) -> dict[str, Any]:
    """The editable values the member has after applying ``fields``."""
    new = {name: fields.get(name, getattr(member, name)) for name in EDITABLE_FIELDS}
    if new["membership_type"] == GUEST and member.membership_type != GUEST:
        new["university_id"] = None  # LIB-MEM-08
    return new


def _validate_update(db: Session, member: Member, user: User, new: dict[str, Any]) -> None:
    """Type rules (409 ``MEMBER_FIELDS_INVALID``) and uniqueness of the resulting values."""
    problems = type_field_problems(new["membership_type"], new["phone"], new["university_id"])
    if problems:
        raise Conflict("The resulting member data is invalid", code="MEMBER_FIELDS_INVALID", details={"fields": problems})
    if new["email"] != member.email:
        _check_unique_email(db, new["email"], own_user_id=user.id)
    if new["university_id"] != member.university_id:
        _check_unique_university_id(db, new["university_id"], own_member_id=member.id)


def _apply_member_update(member: Member, new: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Set the new values on the member and return the audit diff."""
    diff = changes({name: getattr(member, name) for name in new}, new)
    for name, value in new.items():
        setattr(member, name, value)
    member.university_id_key = _university_key(member.university_id)
    return diff


def _sync_user_account(db: Session, now: datetime.datetime, actor: User, user: User, new: dict[str, Any]) -> None:
    """Copy e-mail and name to the user account and record the change."""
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

    new = _resulting_values(member, fields)
    user = get_user_or_404(db, member.user_id)
    _validate_update(db, member, user, new)

    diff = _apply_member_update(member, new)
    _sync_user_account(db, now, actor, user, new)
    if diff:
        _record_member_event(db, now, actor, "member_updated", member, diff)
    return member


# --- membership lifecycle ---------------------------------------------------


def renew_membership(db: Session, now: datetime.datetime, actor: User, member: Member) -> Member:
    """LIB-MEM-09."""
    today = now.date()
    if member.status == STATUS_PASSIVE:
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
    notify_membership_renewed(db, now, member.id, member.valid_until)
    return member


def deactivate_member(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], member: Member
) -> Member:
    """LIB-MEM-10."""
    if member.status == STATUS_PASSIVE:
        raise Conflict("The member is already passive", code="MEMBER_PASSIVE")
    if db.scalar(sa.select(_open_loans(member.id).exists())):
        raise Conflict("The member has open loans", code="MEMBER_HAS_OPEN_LOANS")
    member.status = STATUS_PASSIVE
    _record_member_event(
        db, now, actor, "member_deactivated", member, {"status": {"old": STATUS_ACTIVE, "new": STATUS_PASSIVE}}
    )
    notify_member_deactivated(db, now, member.id)
    reservations.cancel_for_deactivation(db, now, actor, holidays, member)
    return member


def activate_member(db: Session, now: datetime.datetime, actor: User, member: Member) -> Member:
    """LIB-MEM-11."""
    if member.status == STATUS_ACTIVE:
        raise Conflict("The member is already active", code="MEMBER_ALREADY_ACTIVE")
    member.status = STATUS_ACTIVE
    _record_member_event(
        db, now, actor, "member_activated", member, {"status": {"old": STATUS_PASSIVE, "new": STATUS_ACTIVE}}
    )
    return member


# --- summary ----------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class MemberActivity:
    """Loan, reservation and fee figures of a member, supplied by modules 5 to 7."""

    open_loans: int = 0
    overdue_loans: int = 0
    active_reservations: int = 0
    outstanding_fees: Decimal = ZERO
    accrued_late_fees: Decimal = ZERO


def member_activity(
    db: Session, member: Member, today: datetime.date, holidays: Container[datetime.date]
) -> MemberActivity:
    open_loans = _open_loans(member.id).subquery()
    open_count, overdue_count = db.execute(
        sa.select(
            sa.func.count(),
            sa.func.count().filter(open_loans.c.due_date < today),
        ).select_from(open_loans)
    ).one()
    return MemberActivity(
        open_loans=open_count,
        overdue_loans=overdue_count,
        active_reservations=reservations.count_active(db, member.id),
        outstanding_fees=fines.outstanding_fees(db, member.id),
        accrued_late_fees=fines.accrued_late_fees(db, member.id, today, holidays),
    )


def borrowing_blockers(member: Member, activity: MemberActivity, today: datetime.date) -> list[str]:
    """LIB-MEM-12: the codes of LIB-LOAN-05 steps 1 to 5 that currently apply, in order."""
    reasons: list[str] = []
    if member.status == STATUS_PASSIVE:
        reasons.append("MEMBER_PASSIVE")
    if today > member.valid_until:
        reasons.append("MEMBERSHIP_EXPIRED")
    if activity.overdue_loans > 0:
        reasons.append("MEMBER_HAS_OVERDUE")
    if activity.outstanding_fees + activity.accrued_late_fees >= BLOCKING_DEBT:
        reasons.append("MEMBER_BLOCKED_BY_DEBT")
    if activity.open_loans >= MEMBERSHIP_TYPES[member.membership_type].loan_limit:
        reasons.append("LOAN_LIMIT_REACHED")
    return reasons
