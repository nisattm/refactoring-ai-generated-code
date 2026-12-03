"""Event endpoints (section 28.3)."""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request

from lms.api.common import (
    PathId,
    app_settings,
    fields_set,
    is_member,
    is_staff,
    optional_date,
    own_member_id,
    own_or_staff_guard,
    reject_nulls,
    request_now,
    required_date_range,
)
from lms.auth.deps import AnyUser, CurrentPrincipal, Principal, StaffOnly
from lms.core.db import SessionDep
from lms.core.errors import NotFound, ValidationFailed, reference_not_found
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

EventId = PathId
SeriesId = PathId
RegistrationId = PathId
MemberId = PathId

_own_or_staff = own_or_staff_guard("event data")  # LIB-AUTH-25


# --- events ------------------------------------------------------------------------------------


@router.post("/events", response_model=EventOut, status_code=201)
def create_event(body: EventCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> EventOut:
    settings = app_settings(request)
    event = event_service.create_event(
        db, request_now(request), settings.holidays, staff.user, body.model_dump()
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
        chunk = paginate_sequence(selection, page)
        return Page[EventOut](
            items=[event_service.to_out(db, e) for e in chunk.items],
            page=chunk.page,
            page_size=chunk.page_size,
            total=chunk.total,
        )
    return paginate(db, selection, page, lambda e: event_service.to_out(db, e))


@router.post("/events/process", response_model=ProcessOut)
def process_events(request: Request, db: SessionDep, staff: StaffOnly) -> ProcessOut:
    completed, no_shows, bans, reminders = process_service.process(db, request_now(request), staff.user)
    return ProcessOut(completed_events=completed, no_shows=no_shows, bans=bans, reminders=reminders)


@router.get("/events/{event_id}", response_model=EventOut)
def get_event(event_id: EventId, db: SessionDep, principal: AnyUser) -> EventOut:
    event = event_service.get_event_or_404(db, event_id)
    if event.status == "draft" and not is_staff(principal):
        raise NotFound(f"Event {event_id} does not exist", details={"resource": "event", "id": event_id})
    return event_service.to_out(db, event)


@router.patch("/events/{event_id}", response_model=EventOut)
def update_event(event_id: EventId, body: EventPatchIn, request: Request, db: SessionDep, staff: StaffOnly) -> EventOut:
    settings = app_settings(request)
    fields = fields_set(body)
    reject_nulls({name: value for name, value in fields.items() if name != "room_id"})
    event = event_service.get_event_or_404(db, event_id)
    updated = event_service.update_event(db, request_now(request), settings.holidays, staff.user, event, fields)
    return event_service.to_out(db, updated)


@router.post("/events/{event_id}/publish", response_model=EventOut)
def publish_event(event_id: EventId, request: Request, db: SessionDep, staff: StaffOnly) -> EventOut:
    settings = app_settings(request)
    event = event_service.get_event_or_404(db, event_id)
    published = event_service.publish(db, request_now(request), settings.holidays, staff.user, event)
    return event_service.to_out(db, published)


@router.post("/events/{event_id}/cancel", response_model=EventOut)
def cancel_event(event_id: EventId, request: Request, db: SessionDep, staff: StaffOnly) -> EventOut:
    event = event_service.get_event_or_404(db, event_id)
    return event_service.to_out(db, event_service.cancel(db, request_now(request), staff.user, event))


# --- series --------------------------------------------------------------------------------------


@router.post("/event-series", response_model=SeriesCreatedOut, status_code=201)
def create_series(body: SeriesCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> SeriesCreatedOut:
    settings = app_settings(request)
    data = body.model_dump(exclude={"first_date", "weeks"})
    series_id, created, skipped = event_service.create_series(
        db, request_now(request), settings.holidays, staff.user, data, body.first_date, body.weeks
    )
    return SeriesCreatedOut(
        series_id=series_id, created=created, skipped=[SkippedOut(**s) for s in skipped]
    )


@router.post("/event-series/{series_id}/cancel", response_model=SeriesCancelledOut)
def cancel_series(series_id: SeriesId, request: Request, db: SessionDep, staff: StaffOnly) -> SeriesCancelledOut:
    cancelled = event_service.cancel_series(db, request_now(request), staff.user, series_id)
    return SeriesCancelledOut(cancelled=cancelled)


# --- registrations ---------------------------------------------------------------------------------


@router.post("/events/{event_id}/registrations", response_model=RegistrationOut, status_code=201)
def register(
    event_id: EventId, body: RegistrationCreateIn, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> RegistrationOut:
    settings = app_settings(request)
    if is_member(principal):
        if body.member_id is not None:
            raise ValidationFailed.single("member_id", "members register themselves and must not send member_id")
        member_id = own_member_id(principal)
    else:
        if body.member_id is None:
            raise ValidationFailed.single("member_id", "member_id is required for librarians and admins")
        member_id = body.member_id
    event = event_service.get_event_or_404(db, event_id)
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)
    reg = registration_service.register(db, request_now(request), settings.holidays, principal.user, event, member)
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
    _own_or_staff(principal, member.id)
    stmt = registration_service.member_registrations_stmt(member.id, status, first_date, last_date)
    return paginate(db, stmt, page, lambda r: registration_service.to_out(db, r))


def _registration_for(db: SessionDep, principal: Principal, registration_id: int) -> EventRegistration:
    reg = registration_service.get_registration_or_404(db, registration_id)
    _own_or_staff(principal, reg.member_id)
    return reg


@router.post("/event-registrations/{registration_id}/cancel", response_model=RegistrationOut)
def cancel_registration(
    registration_id: RegistrationId, request: Request, db: SessionDep, principal: CurrentPrincipal
) -> RegistrationOut:
    now = request_now(request)
    reg = _registration_for(db, principal, registration_id)
    cancelled = registration_service.cancel(db, now, principal.user, reg, by_member=is_member(principal))
    return registration_service.to_out(db, cancelled)


@router.post("/event-registrations/{registration_id}/check-in", response_model=RegistrationOut)
def check_in(registration_id: RegistrationId, request: Request, db: SessionDep, staff: StaffOnly) -> RegistrationOut:
    now = request_now(request)
    reg = registration_service.get_registration_or_404(db, registration_id)
    return registration_service.to_out(db, registration_service.check_in(db, now, staff.user, reg))


# --- bans -------------------------------------------------------------------------------------------


@router.get("/members/{member_id}/event-bans", response_model=Page[BanOut])
def list_member_bans(member_id: MemberId, db: SessionDep, principal: CurrentPrincipal, page: PageDep) -> Page[BanOut]:
    member = get_member_or_404(db, member_id)
    _own_or_staff(principal, member.id)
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
    start, end = required_date_range(first, to, 365)
    stmt = usage.attendance(db, start, end, branch_id=branch_id, kind=kind)
    return paginate(db, stmt, page, lambda e: usage.attendance_out(db, e))
