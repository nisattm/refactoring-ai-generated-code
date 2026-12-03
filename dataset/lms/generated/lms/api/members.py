"""Member endpoints (section 7.3)."""

from __future__ import annotations

import datetime
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request

from lms.access import usage as access_usage
from lms.api.common import (
    NO_MEMBER_RECORD,
    PositiveId,
    apply_filters,
    changed_fields,
    not_found,
    now_of,
    require_own,
    search_needle,
    search_page,
    settings_of,
    today_of,
)
from lms.auth.deps import CurrentPrincipal, StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep
from lms.core.text import normalize
from lms.courses import usage as course_usage
from lms.digital import usage as digital_usage
from lms.donations import usage as donation_usage
from lms.equipment import usage as equipment_usage
from lms.events import usage as event_usage
from lms.fines.schemas import balance_out
from lms.ill import usage as ill_usage
from lms.members import service
from lms.members.models import Member
from lms.members.schemas import (
    BorrowingOut,
    MemberCreateIn,
    MemberMeOut,
    MemberOut,
    MemberPatchIn,
    MemberStatus,
    MembershipTypeName,
    MemberSummaryOut,
    member_out,
)
from lms.messaging import usage as message_usage
from lms.printing import usage as printing_usage
from lms.programs import usage as program_usage
from lms.rooms import usage as room_usage
from lms.suggestions import usage as suggestion_usage

router = APIRouter(prefix="/members", tags=["members"])

MemberId = PositiveId

OWN_RECORD_ONLY = "Only your own member record can be accessed"


def _member_list_stmt(
    day: datetime.date,
    membership_type: str | None,
    status: str | None,
    home_branch_id: int | None,
    membership_valid: bool | None,
) -> sa.Select[tuple[Member]]:
    stmt = sa.select(Member).order_by(Member.id)
    stmt = apply_filters(
        stmt,
        (Member.membership_type, membership_type),
        (Member.status, status),
        (Member.home_branch_id, home_branch_id),
    )
    if membership_valid is not None:
        valid = sa.and_(Member.status == "active", Member.valid_until >= day)
        stmt = stmt.where(valid if membership_valid else sa.not_(valid))
    return stmt


def _member_matches(member: Member, needle: str) -> bool:
    values = (member.full_name, member.email, member.member_no, member.university_id)
    return any(needle in normalize(value) for value in values if value is not None)


def _build_summary(
    db: SessionDep,
    now: datetime.datetime,
    member: Member,
    activity: service.MemberActivity,
    reasons: list[str],
) -> MemberSummaryOut:
    """The member summary: the member's own figures plus one summary per usage module."""
    return MemberSummaryOut(
        member=member_out(member, now.date()),
        open_loans=activity.open_loans,
        overdue_loans=activity.overdue_loans,
        active_reservations=activity.active_reservations,
        balance=balance_out(activity.outstanding_fees, activity.accrued_late_fees),
        borrowing=BorrowingOut(eligible=not reasons, reasons=reasons),
        rooms=room_usage.member_summary(db, now, member.id),
        equipment=equipment_usage.member_summary(db, now, member.id),
        digital=digital_usage.member_summary(db, now, member.id),
        ill=ill_usage.member_summary(db, now.date(), member.id),
        events=event_usage.member_summary(db, now, member.id),
        course_reserves=course_usage.member_summary(db, now, member.id),
        donations=donation_usage.member_summary(db, now, member.id),
        suggestions=suggestion_usage.member_summary(db, now, member.id),
        programs=program_usage.member_summary(db, now, member.id),
        messages=message_usage.member_summary(db, now, member.id),
        access=access_usage.member_summary(db, now, member.id),
        printing=printing_usage.member_summary(db, now, member),
    )


@router.post("", response_model=MemberOut, status_code=201)
def register_member(body: MemberCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> MemberOut:
    now = now_of(request)
    member = service.register_member(db, now, staff.user, **body.model_dump())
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
    stmt = _member_list_stmt(day, membership_type, status, home_branch_id, membership_valid)
    return search_page(db, stmt, page, search_needle(q), _member_matches, lambda m: member_out(m, day))


@router.get("/me", response_model=MemberMeOut)
def get_own_member(request: Request, db: SessionDep, principal: CurrentPrincipal) -> MemberMeOut:
    member_id = principal.user.member_id
    member = db.get(Member, member_id) if member_id is not None else None
    if member is None:
        raise not_found("member", message=NO_MEMBER_RECORD)
    card = access_usage.active_card(db, member.id)  # LIB-ACC-48
    base = member_out(member, today_of(request))
    free_pages_left = printing_usage.current_free_pages_left(db, now_of(request), member)
    return MemberMeOut(
        **base.model_dump(),
        card_no=card.card_no if card is not None else None,  # LIB-ACC-48
        free_pages_left=free_pages_left,  # LIB-PRT-47
    )


@router.get("/{member_id}", response_model=MemberOut)
def get_member(member_id: MemberId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> MemberOut:
    member = service.get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_RECORD_ONLY)
    return member_out(member, today_of(request))


@router.patch("/{member_id}", response_model=MemberOut)
def update_member(
    member_id: MemberId, body: MemberPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> MemberOut:
    now = now_of(request)
    member = service.get_member_or_404(db, member_id)
    return member_out(service.update_member(db, now, staff.user, member, changed_fields(body)), now.date())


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
def member_summary(member_id: MemberId, request: Request, db: SessionDep, principal: CurrentPrincipal) -> MemberSummaryOut:
    day = today_of(request)
    member = service.get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_RECORD_ONLY)
    now = now_of(request)
    activity = service.member_activity(db, member, now, settings_of(request).holidays)
    reasons = service.borrowing_blockers(member, activity, day)
    return _build_summary(db, now, member, activity, reasons)
