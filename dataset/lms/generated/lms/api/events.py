"""Event endpoints (section 28.3)."""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request

from lms.api.common import (
    PositiveId,
    acting_member_id,
    changed_fields,
    get_or_reference_404,
    is_member,
    is_staff,
    not_found,
    now_of,
    optional_date,
    paginate_mapped,
    reject_nulls,
    require_own,
    required_date_range,
    settings_of,
)
from lms.auth.deps import AnyUser, CurrentPrincipal, Principal, StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate, paginate_sequence
from lms.events import events as event_service
from lms.events import process as process_service
from lms.events import registrations as registration_service
from lms.events import usage
from lms.events.models import EventBan, EventRegistration
from lms.events.schemas import (
    AttendanceOut,
    BanOut,
    EventCreateIn,
    EventKind,
    EventOut,
    EventPatchIn,
    EventStatus,
    ProcessOut,
    RegistrationCreateIn,
    RegistrationOut,
    RegistrationStatus,
    SeriesCancelledOut,
    SeriesCreatedOut,
    SeriesCreateIn,
    SkippedOut,
    ban_out,
)
from lms.members.models import Member
from lms.members.service import get_member_or_404

router = APIRouter(tags=["events"])

EventId = PositiveId
SeriesId = PositiveId
RegistrationId = PositiveId
MemberId = PositiveId

OWN_DATA_ONLY = "Only your own event data can be accessed"


def _registration_for(db: SessionDep, principal: Principal, registration_id: int) -> EventRegistration:
    reg = registration_service.get_registration_or_404(db, registration_id)
    require_own(principal, reg.member_id, OWN_DATA_ONLY)
    return reg


# --- events ------------------------------------------------------------------------------------


@router.post("/events", response_model=EventOut, status_code=201)
def create_event(body: EventCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> EventOut:
    event = event_service.create_event(
        db, now_of(request), settings_of(request).holidays, staff.user, body.model_dump()
    )
    return event_service.to_out(db, event)


@router.get("/events", response_model=Page[EventOut])
def list_events(
    db: SessionDep,
    principal: AnyUser,
    page: PageDep,
    branch_id: Annotated[int | None, Query()] = None,
    kind: Annotated[EventKind | None, Query()] = None,
    status: Annotated[EventStatus | None, Query()] = None,
    first: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
    series_id: Annotated[int | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
) -> Page[EventOut]:
    selection = event_service.list_events(
        db,
        include_drafts=is_staff(principal),
        branch_id=branch_id,
        kind=kind,
        status=status,
        first=optional_date("from", first),
        last=optional_date("to", to),
        series_id=series_id,
        q=q,
    )
    if isinstance(selection, list):
        return paginate_mapped(
            paginate_sequence(selection, page),
            lambda events: [event_service.to_out(db, e) for e in events],
            page_type=Page[EventOut],
        )
    return paginate(db, selection, page, lambda e: event_service.to_out(db, e))


@router.post("/events/process", response_model=ProcessOut)
def process_events(request: Request, db: SessionDep, staff: StaffOnly) -> ProcessOut:
    completed, no_shows, bans, reminders = process_service.process(db, now_of(request), staff.user)
    return ProcessOut(completed_events=completed, no_shows=no_shows, bans=bans, reminders=reminders)


@router.get("/events/{event_id}", response_model=EventOut)
def get_event(event_id: EventId, db: SessionDep, principal: AnyUser) -> EventOut:
    event = event_service.get_event_or_404(db, event_id)
    if event.status == "draft" and not is_staff(principal):
        raise not_found("event", event_id)
    return event_service.to_out(db, event)


@router.patch("/events/{event_id}", response_model=EventOut)
def update_event(event_id: EventId, body: EventPatchIn, request: Request, db: SessionDep, staff: StaffOnly) -> EventOut:
    fields = changed_fields(body)
    reject_nulls(fields, exempt={"room_id"})
    event = event_service.get_event_or_404(db, event_id)
    updated = event_service.update_event(
        db, now_of(request), settings_of(request).holidays, staff.user, event, fields
    )
    return event_service.to_out(db, updated)


@router.post("/events/{event_id}/publish", response_model=EventOut)
def publish_event(event_id: EventId, request: Request, db: SessionDep, staff: StaffOnly) -> EventOut:
    event = event_service.get_event_or_404(db, event_id)
    published = event_service.publish(db, now_of(request), settings_of(request).holidays, staff.user, event)
    return event_service.to_out(db, published)


@router.post("/events/{event_id}/cancel", response_model=EventOut)
def cancel_event(event_id: EventId, request: Request, db: SessionDep, staff: StaffOnly) -> EventOut:
    event = event_service.get_event_or_404(db, event_id)
    return event_service.to_out(db, event_service.cancel(db, now_of(request), staff.user, event))


# --- series --------------------------------------------------------------------------------------


@router.post("/event-series", response_model=SeriesCreatedOut, status_code=201)
def create_series(body: SeriesCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> SeriesCreatedOut:
    data = body.model_dump(exclude={"first_date", "weeks"})
    series_id, created, skipped = event_service.create_series(
        db, now_of(request), settings_of(request).holidays, staff.user, data, body.first_date, body.weeks
    )
    return SeriesCreatedOut(series_id=series_id, created=created, skipped=[SkippedOut(**s) for s in skipped])


@router.post("/event-series/{series_id}/cancel", response_model=SeriesCancelledOut)
def cancel_series(series_id: SeriesId, request: Request, db: SessionDep, staff: StaffOnly) -> SeriesCancelledOut:
    cancelled = event_service.cancel_series(db, now_of(request), staff.user, series_id)
    return SeriesCancelledOut(cancelled=cancelled)


# --- registrations ---------------------------------------------------------------------------------


@router.post("/events/{event_id}/registrations", response_model=RegistrationOut, status_code=201)
def register(
    event_id: EventId, body: RegistrationCreateIn, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> RegistrationOut:
    member_id = acting_member_id(
        principal, body.member_id, member_sent="members register themselves and must not send member_id"
    )
    event = event_service.get_event_or_404(db, event_id)
    member = get_or_reference_404(db, Member, "member_id", member_id)
    reg = registration_service.register(
        db, now_of(request), settings_of(request).holidays, principal.user, event, member
    )
    return registration_service.to_out(db, reg, event)


@router.get("/events/{event_id}/registrations", response_model=Page[RegistrationOut])
def list_event_registrations(
    event_id: EventId,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    status: Annotated[RegistrationStatus | None, Query()] = None,
) -> Page[RegistrationOut]:
    event = event_service.get_event_or_404(db, event_id)
    stmt = registration_service.event_registrations_stmt(event.id, status)
    return paginate(db, stmt, page, lambda r: registration_service.to_out(db, r, event))


@router.get("/members/{member_id}/event-registrations", response_model=Page[RegistrationOut])
def list_member_registrations(
    member_id: MemberId,
    db: SessionDep,
    principal: CurrentPrincipal,
    page: PageDep,
    status: Annotated[RegistrationStatus | None, Query()] = None,
    first: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
) -> Page[RegistrationOut]:
    first_date = optional_date("from", first)
    last_date = optional_date("to", to)
    member = get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_DATA_ONLY)
    stmt = registration_service.member_registrations_stmt(member.id, status, first_date, last_date)
    return paginate(db, stmt, page, lambda r: registration_service.to_out(db, r))


@router.post("/event-registrations/{registration_id}/cancel", response_model=RegistrationOut)
def cancel_registration(
    registration_id: RegistrationId, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> RegistrationOut:
    now = now_of(request)
    reg = _registration_for(db, principal, registration_id)
    cancelled = registration_service.cancel(db, now, principal.user, reg, by_member=is_member(principal))
    return registration_service.to_out(db, cancelled)


@router.post("/event-registrations/{registration_id}/check-in", response_model=RegistrationOut)
def check_in(registration_id: RegistrationId, request: Request, db: SessionDep, staff: StaffOnly) -> RegistrationOut:
    now = now_of(request)
    reg = registration_service.get_registration_or_404(db, registration_id)
    return registration_service.to_out(db, registration_service.check_in(db, now, staff.user, reg))


# --- bans -------------------------------------------------------------------------------------------


@router.get("/members/{member_id}/event-bans", response_model=Page[BanOut])
def list_member_bans(member_id: MemberId, db: SessionDep, principal: CurrentPrincipal, page: PageDep) -> Page[BanOut]:
    member = get_member_or_404(db, member_id)
    require_own(principal, member.id, OWN_DATA_ONLY)
    stmt = sa.select(EventBan).where(EventBan.member_id == member.id).order_by(EventBan.starts_on, EventBan.id)
    return paginate(db, stmt, page, ban_out)


# --- report ----------------------------------------------------------------------------------------


@router.get("/reports/event-attendance", response_model=Page[AttendanceOut])
def event_attendance_report(
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    first: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    kind: Annotated[EventKind | None, Query()] = None,
) -> Page[AttendanceOut]:
    start, end = required_date_range(first, to)
    stmt = usage.attendance(db, start, end, branch_id=branch_id, kind=kind)
    return paginate(db, stmt, page, lambda e: usage.attendance_out(db, e))
