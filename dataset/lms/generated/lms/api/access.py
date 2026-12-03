"""Member card and building access endpoints (section 36.3)."""

from __future__ import annotations

import datetime
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Path, Query, Request
from sqlalchemy.orm import Session

from lms.access import bans, cards, gate, occupancy, passes
from lms.access import reports as access_reports
from lms.access.models import AccessAlert, AccessBan, Card, Visit
from lms.access.schemas import (
    AlertOut,
    BanIn,
    BanOut,
    CardDetailOut,
    CardMemberOut,
    CardOut,
    DayPassIn,
    DayPassOut,
    InsideOut,
    OccupancyOut,
    PassStatus,
    ProcessOut,
    ReportIn,
    ScanIn,
    ScanOut,
    SettingsIn,
    SettingsOut,
    VisitOut,
    VisitsReportOut,
    ban_out,
    card_out,
    day_pass_out,
    visit_out,
)
from lms.api.common import (
    PositiveId,
    changed_fields,
    get_or_reference_404,
    not_found,
    now_of,
    optional_date,
    require_exactly_one,
    require_own,
    required_date_range,
    settings_of,
)
from lms.auth.deps import AdminOnly, CurrentPrincipal, StaffOnly
from lms.branches.models import Branch
from lms.branches.service import get_branch_or_404
from lms.core.clock import LOCAL_TZ
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate, paginate_sequence
from lms.core.timeutil import format_datetime
from lms.members.models import Member
from lms.members.service import get_member_or_404

router = APIRouter(tags=["access"])

MemberId = PositiveId
BranchId = PositiveId
PassId = PositiveId
VisitId = PositiveId
BanId = PositiveId
CardNo = Annotated[str, Path(min_length=1)]

#: LIB-AUTH-25: a member may only address their own cards, visits and bans.
OWN_DATA_ONLY = "Only your own data can be accessed"


def _card_list_stmt(member_id: int) -> sa.Select[tuple[Card]]:
    return sa.select(Card).where(Card.member_id == member_id).order_by(Card.issued_on.desc(), Card.id.desc())


def _ban_list_stmt(member_id: int) -> sa.Select[tuple[AccessBan]]:
    return (
        sa.select(AccessBan)
        .where(AccessBan.member_id == member_id)
        .order_by(AccessBan.starts_on.desc(), AccessBan.id.desc())
    )


def _alert_list_stmt() -> sa.Select[tuple[AccessAlert]]:
    return sa.select(AccessAlert).order_by(AccessAlert.at.desc(), AccessAlert.id.desc())


def _day_bounds(
    start: datetime.date | None, end: datetime.date | None
) -> tuple[datetime.datetime | None, datetime.datetime | None]:
    """The local-time bounds ``[first, after)`` of the days ``start`` to ``end`` (both included)."""
    first = datetime.datetime.combine(start, datetime.time.min, LOCAL_TZ) if start is not None else None
    after = None
    if end is not None and end < datetime.date.max:
        after = datetime.datetime.combine(end + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return first, after


def _visit_stmt(
    member_id: int,
    start: datetime.date | None,
    end: datetime.date | None,
    branch_id: int | None,
) -> sa.Select[tuple[Visit]]:
    stmt = sa.select(Visit).where(Visit.member_id == member_id).order_by(Visit.entered_at.desc(), Visit.id.desc())
    first, after = _day_bounds(start, end)
    if first is not None:
        stmt = stmt.where(Visit.entered_at >= first)
    if after is not None:
        stmt = stmt.where(Visit.entered_at < after)
    if branch_id is not None:
        stmt = stmt.where(Visit.branch_id == branch_id)
    return stmt


def _card_member(db: Session, card: Card) -> Member:
    member = db.get(Member, card.member_id)
    if member is None:
        raise not_found("member", card.member_id)
    return member


def _card_detail_out(db: Session, card: Card) -> CardDetailOut:
    member = _card_member(db, card)
    return CardDetailOut(
        **card_out(card).model_dump(),
        member=CardMemberOut(
            id=member.id,
            member_no=member.member_no,
            full_name=member.full_name,
            membership_type=member.membership_type,
            status=member.status,
        ),
    )


def _alert_out(db: Session, alert: AccessAlert) -> AlertOut:
    return AlertOut(
        card_no=db.get(Card, alert.card_id).card_no, branch_id=alert.branch_id, at=format_datetime(alert.at)
    )


# --- cards ------------------------------------------------------------------------------------------


@router.post("/members/{member_id}/cards", response_model=CardOut, status_code=201)
def issue_card(member_id: MemberId, request: Request, db: SessionDep, staff: StaffOnly) -> CardOut:
    member = get_member_or_404(db, member_id)
    return card_out(cards.issue_card(db, now_of(request), staff.user, member))


@router.get("/members/{member_id}/cards", response_model=Page[CardOut])
def list_cards(member_id: MemberId, db: SessionDep, principal: CurrentPrincipal, page: PageDep) -> Page[CardOut]:
    member = get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_DATA_ONLY)
    return paginate(db, _card_list_stmt(member.id), page, card_out)


@router.get("/cards/{card_no}", response_model=CardDetailOut)
def get_card(card_no: CardNo, db: SessionDep, _: StaffOnly) -> CardDetailOut:
    return _card_detail_out(db, cards.get_card_or_404(db, card_no))


@router.post("/cards/{card_no}/report", response_model=CardOut)
def report_card(
    card_no: CardNo, body: ReportIn, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> CardOut:
    card = cards.get_card_or_404(db, card_no)
    require_own(principal, card.member_id, OWN_DATA_ONLY)
    return card_out(cards.report_card(db, now_of(request), principal.user, card, body.reason))


# --- settings and occupancy -----------------------------------------------------------------------------


@router.put("/access-settings/{branch_id}", response_model=SettingsOut)
def put_settings(
    branch_id: BranchId, body: SettingsIn, request: Request, db: SessionDep, admin: AdminOnly
) -> SettingsOut:
    branch = get_branch_or_404(db, branch_id)
    return occupancy.update_settings(db, now_of(request), admin.user, branch.id, changed_fields(body))


@router.get("/access-settings/{branch_id}", response_model=SettingsOut)
def get_settings(branch_id: BranchId, db: SessionDep, _: StaffOnly) -> SettingsOut:
    branch = get_branch_or_404(db, branch_id)
    return occupancy.settings_out(db, branch.id)


@router.get("/branches/{branch_id}/occupancy", response_model=OccupancyOut)
def get_occupancy(branch_id: BranchId, db: SessionDep, _: CurrentPrincipal) -> OccupancyOut:
    branch = get_branch_or_404(db, branch_id)
    return occupancy.occupancy_out(db, branch.id)


@router.get("/branches/{branch_id}/inside", response_model=Page[InsideOut])
def get_inside(branch_id: BranchId, db: SessionDep, _: StaffOnly, page: PageDep) -> Page[InsideOut]:
    branch = get_branch_or_404(db, branch_id)
    return paginate(db, occupancy.inside_stmt(branch.id), page, lambda v: occupancy.inside_out(db, v))


# --- gate -------------------------------------------------------------------------------------------


@router.post("/access/scan", response_model=ScanOut)
def scan(body: ScanIn, request: Request, db: SessionDep, staff: StaffOnly) -> ScanOut:
    require_exactly_one(("card_no", body.card_no), ("pass_code", body.pass_code))
    branch = get_or_reference_404(db, Branch, "branch_id", body.branch_id)
    return gate.scan(
        db,
        now_of(request),
        staff.user,
        settings_of(request).holidays,
        branch,
        body.direction,
        body.card_no,
        body.pass_code,
    )


@router.get("/access/alerts", response_model=Page[AlertOut])
def list_alerts(db: SessionDep, _: StaffOnly, page: PageDep) -> Page[AlertOut]:
    return paginate(db, _alert_list_stmt(), page, lambda alert: _alert_out(db, alert))


@router.post("/visits/{visit_id}/close", response_model=VisitOut)
def close_visit(visit_id: VisitId, request: Request, db: SessionDep, staff: StaffOnly) -> VisitOut:
    visit = gate.get_visit_or_404(db, visit_id)
    return visit_out(gate.close_by_hand(db, now_of(request), staff.user, visit))


@router.post("/access/process", response_model=ProcessOut)
def process(request: Request, db: SessionDep, staff: StaffOnly) -> ProcessOut:
    return gate.process(db, now_of(request), staff.user, settings_of(request).holidays)


# --- day passes -------------------------------------------------------------------------------------


@router.post("/day-passes", response_model=DayPassOut, status_code=201)
def sell_pass(body: DayPassIn, request: Request, db: SessionDep, staff: StaffOnly) -> DayPassOut:
    branch = get_or_reference_404(db, Branch, "branch_id", body.branch_id)
    return day_pass_out(passes.sell_pass(db, now_of(request), staff.user, branch, body.visitor_name))


@router.get("/day-passes", response_model=Page[DayPassOut])
def list_passes(
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    branch_id: Annotated[int | None, Query()] = None,
    valid_on: Annotated[str | None, Query()] = None,
    status: Annotated[PassStatus | None, Query()] = None,
) -> Page[DayPassOut]:
    stmt = passes.list_stmt(branch_id=branch_id, valid_on=optional_date("valid_on", valid_on), status=status)
    return paginate(db, stmt, page, day_pass_out)


@router.post("/day-passes/{pass_id}/cancel", response_model=DayPassOut)
def cancel_pass(pass_id: PassId, request: Request, db: SessionDep, staff: StaffOnly) -> DayPassOut:
    day_pass = passes.get_pass_or_404(db, pass_id)
    return day_pass_out(passes.cancel_pass(db, now_of(request), staff.user, day_pass))


# --- bans -------------------------------------------------------------------------------------------


@router.post("/members/{member_id}/access-bans", response_model=BanOut, status_code=201)
def create_ban(member_id: MemberId, body: BanIn, request: Request, db: SessionDep, staff: StaffOnly) -> BanOut:
    now = now_of(request)
    member = get_member_or_404(db, member_id)
    ban = bans.create_ban(db, now, staff.user, member, body.reason, body.starts_on, body.ends_on)
    return ban_out(ban, now.date())


@router.get("/members/{member_id}/access-bans", response_model=Page[BanOut])
def list_bans(
    member_id: MemberId, request: Request, db: SessionDep, principal: CurrentPrincipal, page: PageDep
) -> Page[BanOut]:
    day = now_of(request).date()
    member = get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_DATA_ONLY)
    return paginate(db, _ban_list_stmt(member.id), page, lambda b: ban_out(b, day))


@router.post("/access-bans/{ban_id}/lift", response_model=BanOut)
def lift_ban(ban_id: BanId, request: Request, db: SessionDep, staff: StaffOnly) -> BanOut:
    now = now_of(request)
    ban = bans.get_ban_or_404(db, ban_id)
    return ban_out(bans.lift_ban(db, now, staff.user, ban), now.date())


# --- visits and report ------------------------------------------------------------------------------------


@router.get("/members/{member_id}/visits", response_model=Page[VisitOut])
def list_visits(
    member_id: MemberId,
    db: SessionDep,
    principal: CurrentPrincipal,
    page: PageDep,
    first: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
) -> Page[VisitOut]:
    start = optional_date("from", first)
    end = optional_date("to", to)
    member = get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_DATA_ONLY)
    return paginate(db, _visit_stmt(member.id, start, end, branch_id), page, visit_out)


@router.get("/reports/visits", response_model=Page[VisitsReportOut])
def visits_report(
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    first: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
) -> Page[VisitsReportOut]:
    start, end = required_date_range(first, to)
    return paginate_sequence(access_reports.visits_report(db, start, end, branch_id), page)
