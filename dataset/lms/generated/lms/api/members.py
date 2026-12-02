"""Member endpoints (section 7.3)."""

from __future__ import annotations

import datetime
from contextlib import suppress
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import (
    MemberId,
    ensure_own_or_staff,
    now_of,
    patch_fields,
    search_needle,
    settings_of,
    today_of,
)
from lms.auth.deps import CurrentPrincipal, Principal, StaffOnly
from lms.core.db import SessionDep
from lms.core.errors import NotFound
from lms.core.pagination import Page, PageDep, paginate, paginate_sequence
from lms.core.settings import Settings
from lms.core.text import normalize
from lms.fines.schemas import balance_out
from lms.members import service
from lms.members.models import Member
from lms.members.schemas import (
    BorrowingOut,
    MemberCreateIn,
    MemberOut,
    MemberPatchIn,
    MemberStatus,
    MembershipTypeName,
    MemberSummaryOut,
    member_out,
)

router = APIRouter(prefix="/members", tags=["members"])

_OWN_RECORD_ONLY = "Only your own member record can be accessed"


def _member_list_stmt(
    day: datetime.date,
    *,
    membership_type: MembershipTypeName | None,
    status: MemberStatus | None,
    home_branch_id: int | None,
    membership_valid: bool | None,
) -> sa.Select[tuple[Member]]:
    """Members ordered by id, filtered by the SQL-level criteria; ``day`` decides membership validity."""
    stmt = sa.select(Member).order_by(Member.id)
    if membership_type is not None:
        stmt = stmt.where(Member.membership_type == membership_type)
    if status is not None:
        stmt = stmt.where(Member.status == status)
    if home_branch_id is not None:
        stmt = stmt.where(Member.home_branch_id == home_branch_id)
    if membership_valid is not None:
        valid = sa.and_(Member.status == "active", Member.valid_until >= day)
        stmt = stmt.where(valid if membership_valid else sa.not_(valid))
    return stmt


def _matches_needle(member: Member, needle: str) -> bool:
    """Whether the normalized ``needle`` occurs in the name, e-mail, member number or university id."""
    return any(
        needle in normalize(value)
        for value in (member.full_name, member.email, member.member_no, member.university_id)
        if value is not None
    )


def _member_page(
    db: Session, stmt: sa.Select[tuple[Member]], page: PageDep, day: datetime.date, q: str | None
) -> Page[MemberOut]:
    """One page of the members selected by ``stmt``, narrowed by the text search ``q`` if given."""
    needle = search_needle(q)
    if not needle:
        return paginate(db, stmt, page, lambda m: member_out(m, day))
    # Case-insensitive matching follows LIB-COM-30, which SQLite cannot do for Turkish letters.
    matches = [member_out(m, day) for m in db.scalars(stmt) if _matches_needle(m, needle)]
    return paginate_sequence(matches, page)


def _own_member(db: Session, principal: Principal) -> Member:
    """The member record of the authenticated user; 404 when the user has none."""
    member_id = principal.user.member_id
    if member_id is not None:
        with suppress(NotFound):  # a dangling member id is reported like a missing one
            return service.get_member_or_404(db, member_id)
    raise NotFound("The authenticated user has no member record", details={"resource": "member"})


def _summary_out(db: Session, member: Member, day: datetime.date, settings: Settings) -> MemberSummaryOut:
    """The member with their current activity, balance and borrowing eligibility."""
    activity = service.member_activity(db, member, day, settings.holidays)
    reasons = service.borrowing_blockers(member, activity, day)
    return MemberSummaryOut(
        member=member_out(member, day),
        open_loans=activity.open_loans,
        overdue_loans=activity.overdue_loans,
        active_reservations=activity.active_reservations,
        balance=balance_out(activity.outstanding_fees, activity.accrued_late_fees),
        borrowing=BorrowingOut(eligible=not reasons, reasons=reasons),
    )


@router.post("", response_model=MemberOut, status_code=201)
def register_member(body: MemberCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> MemberOut:
    now = now_of(request)
    member = service.register_member(
        db,
        now,
        staff.user,
        full_name=body.full_name,
        email=body.email,
        phone=body.phone,
        membership_type=body.membership_type,
        university_id=body.university_id,
        home_branch_id=body.home_branch_id,
        password=body.password,
    )
    return member_out(member, now.date())


@router.get("", response_model=Page[MemberOut])
def list_members(
    request: Request,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    q: Annotated[str | None, Query()] = None,
    membership_type: Annotated[MembershipTypeName | None, Query()] = None,
    status: Annotated[MemberStatus | None, Query()] = None,
    home_branch_id: Annotated[int | None, Query()] = None,
    membership_valid: Annotated[bool | None, Query()] = None,
) -> Page[MemberOut]:
    day = today_of(request)
    stmt = _member_list_stmt(
        day,
        membership_type=membership_type,
        status=status,
        home_branch_id=home_branch_id,
        membership_valid=membership_valid,
    )
    return _member_page(db, stmt, page, day, q)


@router.get("/me", response_model=MemberOut)
def get_own_member(request: Request, db: SessionDep, principal: CurrentPrincipal) -> MemberOut:
    return member_out(_own_member(db, principal), today_of(request))


@router.get("/{member_id}", response_model=MemberOut)
def get_member(member_id: MemberId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> MemberOut:
    member = service.get_member_or_404(db, member_id)
    ensure_own_or_staff(principal, member.id, _OWN_RECORD_ONLY)
    return member_out(member, today_of(request))


@router.patch("/{member_id}", response_model=MemberOut)
def update_member(
    member_id: MemberId, body: MemberPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> MemberOut:
    now = now_of(request)
    member = service.get_member_or_404(db, member_id)
    return member_out(service.update_member(db, now, staff.user, member, patch_fields(body)), now.date())


@router.post("/{member_id}/renew-membership", response_model=MemberOut)
def renew_membership(member_id: MemberId, request: Request, db: SessionDep, staff: StaffOnly) -> MemberOut:
    now = now_of(request)
    member = service.get_member_or_404(db, member_id)
    return member_out(service.renew_membership(db, now, staff.user, member), now.date())


@router.post("/{member_id}/deactivate", response_model=MemberOut)
def deactivate_member(member_id: MemberId, request: Request, db: SessionDep, staff: StaffOnly) -> MemberOut:
    now = now_of(request)
    member = service.get_member_or_404(db, member_id)
    deactivated = service.deactivate_member(db, now, staff.user, settings_of(request).holidays, member)
    return member_out(deactivated, now.date())


@router.post("/{member_id}/activate", response_model=MemberOut)
def activate_member(member_id: MemberId, request: Request, db: SessionDep, staff: StaffOnly) -> MemberOut:
    now = now_of(request)
    member = service.get_member_or_404(db, member_id)
    return member_out(service.activate_member(db, now, staff.user, member), now.date())


@router.get("/{member_id}/summary", response_model=MemberSummaryOut)
def member_summary(
    member_id: MemberId, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> MemberSummaryOut:
    day = today_of(request)
    member = service.get_member_or_404(db, member_id)
    ensure_own_or_staff(principal, member.id, _OWN_RECORD_ONLY)
    return _summary_out(db, member, day, settings_of(request))
