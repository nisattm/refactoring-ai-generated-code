"""Events and series (LIB-EVT-01 to LIB-EVT-18)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, NotFound, ValidationFailed, reference_not_found
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.events import queries
from lms.events.checks import check_event, check_on_shift, shape_problems
from lms.events.errors import rule_violation as _error
from lms.events.lifecycle import (
    cancel_event,
    event_label,
    promote_waiting,
)
from lms.events.models import Event, EventSeries
from lms.events.rules import MIN_LEAD_TO_PUBLISH
from lms.events.schemas import EventOut, event_out
from lms.notifications.service import notify_event
from lms.rooms.models import Room
from lms.rooms.schemas import format_time
from lms.staff.models import StaffProfile

# Fields of an event that an update may change.
_UPDATABLE_FIELDS = ("title", "description", "room_id", "date", "start_time", "end_time", "capacity", "fee", "staff_id")

# Changes to these fields notify the members of a published event.
_SCHEDULE_FIELDS = ("date", "start_time", "end_time", "room_id")


def get_event_or_404(db: Session, event_id: int) -> Event:
    event = db.get(Event, event_id)
    if event is None:
        raise NotFound(f"Event {event_id} does not exist", details={"resource": "event", "id": event_id})
    return event


def to_out(db: Session, event: Event) -> EventOut:
    return event_out(
        event,
        registered=queries.count_with_status(db, event.id, "registered"),
        waitlisted=queries.count_with_status(db, event.id, "waitlisted"),
        staff_covered=queries.staff_covered(db, event),
    )


# --- create ------------------------------------------------------------------------------------------


def _snapshot(event: Event) -> dict[str, Any]:
    return {
        "title": event.title,
        "description": event.description,
        "room_id": event.room_id,
        "date": event.date.isoformat(),
        "start_time": format_time(event.start_time),
        "end_time": format_time(event.end_time),
        "capacity": event.capacity,
        "fee": format_amount(event.fee),
        "staff_id": event.staff_id,
    }


def _branch_or_404(db: Session, branch_id: int) -> Branch:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    return branch


def _new_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    data: dict[str, Any],
    day: datetime.date,
    series_id: int | None,
) -> Event:
    event = Event(
        title=data["title"],
        description=data["description"],
        kind=data["kind"],
        branch_id=data["branch_id"],
        room_id=data["room_id"],
        date=day,
        start_time=data["start_time"],
        end_time=data["end_time"],
        capacity=data["capacity"],
        fee=data["fee"],
        audience=data["audience"],
        staff_id=data["staff_id"],
        series_id=series_id,
        status="draft",
        created_at=now,
    )
    db.add(event)
    db.flush()
    record(
        db,
        at=now,
        event="event_created",
        actor_user_id=actor.id,
        entity_type="event",
        entity_id=event.id,
        details={
            **_snapshot(event),
            "kind": event.kind,
            "branch_id": event.branch_id,
            "audience": event.audience,
            "series_id": series_id,
        },
    )
    return event


def _resolve(db: Session, data: dict[str, Any]) -> tuple[Branch, Room | None, StaffProfile]:
    problems, room, staff = shape_problems(
        db,
        branch_id=data["branch_id"],
        room_id=data["room_id"],
        staff_id=data["staff_id"],
        start=data["start_time"],
        end=data["end_time"],
        capacity=data["capacity"],
    )
    if problems:
        raise ValidationFailed(problems)
    branch = _branch_or_404(db, data["branch_id"])
    assert staff is not None
    return branch, room, staff


def create_event(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], actor: User, data: dict[str, Any]
) -> Event:
    """LIB-EVT-01, LIB-EVT-02. ``data`` holds every field of LIB-EVT-01 (with defaults filled in)."""
    branch, room, staff = _resolve(db, data)
    check_event(db, now, holidays, branch, room, staff, data["date"], data["start_time"], data["end_time"])
    return _new_event(db, now, actor, data, data["date"], None)


# --- update, publish, cancel -----------------------------------------------------------------------------


def _require_open(event: Event, now: datetime.datetime) -> None:
    if not event.is_open(now):
        raise _error("INVALID_EVENT_STATUS", "The event cannot be changed in its status", status=event.status)


def _check_update_against_registrations(db: Session, event: Event, fields: dict[str, Any]) -> None:
    """The fee is locked by registrations; the capacity cannot drop below the number of registered members."""
    if "fee" in fields and fields["fee"] != event.fee and queries.has_registration(db, event.id):
        raise _error("FEE_LOCKED", "The fee cannot be changed once the event has registrations")
    registered = queries.count_with_status(db, event.id, "registered")
    if "capacity" in fields and fields["capacity"] < registered:
        raise _error(
            "CAPACITY_BELOW_REGISTERED", "The capacity is below the number of registrations", registered=registered
        )


def update_event(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor: User,
    event: Event,
    fields: dict[str, Any],
) -> Event:
    """LIB-EVT-04 to LIB-EVT-07."""
    new = {name: fields.get(name, getattr(event, name)) for name in _UPDATABLE_FIELDS}
    problems, room, staff = shape_problems(
        db,
        branch_id=event.branch_id,
        room_id=new["room_id"],
        staff_id=new["staff_id"],
        start=new["start_time"],
        end=new["end_time"],
        capacity=new["capacity"],
        check_room="room_id" in fields or "capacity" in fields,
        check_staff="staff_id" in fields,
    )
    if problems:
        raise ValidationFailed(problems)
    assert staff is not None
    _require_open(event, now)

    branch = _branch_or_404(db, event.branch_id)
    check_event(
        db, now, holidays, branch, room, staff, new["date"], new["start_time"], new["end_time"], exclude_id=event.id
    )
    if event.status == "published":
        candidate = Event(
            branch_id=event.branch_id,
            staff_id=new["staff_id"],
            date=new["date"],
            start_time=new["start_time"],
            end_time=new["end_time"],
        )
        check_on_shift(db, candidate)
    _check_update_against_registrations(db, event, fields)

    old = _snapshot(event)
    old_capacity = event.capacity
    for name, value in new.items():
        setattr(event, name, value)
    diff = changes(old, _snapshot(event))
    if diff:
        record(
            db, at=now, event="event_updated", actor_user_id=actor.id, entity_type="event", entity_id=event.id, details=diff
        )
    if event.status == "published" and any(k in diff for k in _SCHEDULE_FIELDS):
        for reg in queries.active_registrations(db, event.id):
            notify_event(
                db,
                now,
                reg.member_id,
                "event_changed",
                f"The event {event_label(event)} was changed.",
                event_id=event.id,
            )
    if event.capacity > old_capacity:
        db.flush()
        promote_waiting(db, now, actor, event)
    return event


def publish(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], actor: User, event: Event
) -> Event:
    """LIB-EVT-03."""
    if event.status != "draft":
        raise _error("INVALID_EVENT_STATUS", "Only a draft event can be published", status=event.status)
    branch = _branch_or_404(db, event.branch_id)
    room = db.get(Room, event.room_id) if event.room_id is not None else None
    staff = db.get(StaffProfile, event.staff_id)
    assert staff is not None
    check_event(
        db, now, holidays, branch, room, staff, event.date, event.start_time, event.end_time, exclude_id=event.id
    )
    if event.start_at - now < MIN_LEAD_TO_PUBLISH:
        raise _error("EVENT_TOO_SOON", "The event starts in less than 24 hours")
    check_on_shift(db, event)
    event.status = "published"
    event.published_at = now
    record(
        db,
        at=now,
        event="event_published",
        actor_user_id=actor.id,
        entity_type="event",
        entity_id=event.id,
        details={"date": event.date.isoformat()},
    )
    return event


def cancel(db: Session, now: datetime.datetime, actor: User, event: Event) -> Event:
    """LIB-EVT-10."""
    _require_open(event, now)
    cancel_event(db, now, actor, event, "staff_request")
    return event


# --- series ------------------------------------------------------------------------------------------


def create_series(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor: User,
    data: dict[str, Any],
    first_date: datetime.date,
    weeks: int,
) -> tuple[int, list[int], list[dict[str, Any]]]:
    """LIB-EVT-13, LIB-EVT-14."""
    branch, room, staff = _resolve(db, data)
    valid: list[datetime.date] = []
    skipped: list[dict[str, Any]] = []
    for k in range(weeks):
        day = first_date + datetime.timedelta(days=7 * k)
        try:
            check_event(db, now, holidays, branch, room, staff, day, data["start_time"], data["end_time"])
        except Conflict as exc:
            skipped.append({"date": day, "error_code": exc.code})
        else:
            valid.append(day)
    if not valid:
        raise Conflict(
            "No event of the series can be created",
            code="SERIES_EMPTY",
            details={"skipped": [{"date": s["date"].isoformat(), "error_code": s["error_code"]} for s in skipped]},
        )
    series = EventSeries(created_at=now, created_by=actor.id)
    db.add(series)
    db.flush()
    created = [_new_event(db, now, actor, data, day, series.id).id for day in valid]
    record(
        db,
        at=now,
        event="event_series_created",
        actor_user_id=actor.id,
        entity_type="event_series",
        entity_id=series.id,
        details={"created": created, "skipped": len(skipped), "weeks": weeks, "first_date": first_date.isoformat()},
    )
    return series.id, created, skipped


def cancel_series(db: Session, now: datetime.datetime, actor: User, series_id: int) -> list[int]:
    """LIB-EVT-17."""
    series = db.get(EventSeries, series_id)
    if series is None:
        raise NotFound(f"Event series {series_id} does not exist", details={"resource": "event_series", "id": series_id})
    cancelled: list[int] = []
    for event in queries.upcoming_or_draft(db, Event.series_id == series_id, now=now):
        if event.start_at <= now:  # events that already started are not changed
            continue
        cancel_event(db, now, actor, event, "series_cancelled")
        cancelled.append(event.id)
    record(
        db,
        at=now,
        event="event_series_cancelled",
        actor_user_id=actor.id,
        entity_type="event_series",
        entity_id=series.id,
        details={"cancelled": cancelled},
    )
    return cancelled


# --- closures (LIB-EVT-12) ---------------------------------------------------------------------------


def cancel_for_closure(db: Session, now: datetime.datetime, actor: User, branch_id: int, day: datetime.date) -> int:
    """The ``draft`` and ``published`` events of the branch on a closure date are cancelled (``branch_closed``)."""
    events = db.scalars(
        sa.select(Event)
        .where(Event.branch_id == branch_id, Event.date == day, Event.status.in_(queries.OPEN_STATUSES))
        .order_by(Event.start_time, Event.id)
    ).all()
    for event in events:
        cancel_event(db, now, actor, event, "branch_closed")
    return len(events)


# --- lists -------------------------------------------------------------------------------------------


def list_events(
    db: Session,
    *,
    include_drafts: bool,
    branch_id: int | None = None,
    kind: str | None = None,
    status: str | None = None,
    first: datetime.date | None = None,
    last: datetime.date | None = None,
    series_id: int | None = None,
    q: str | None = None,
) -> sa.Select[tuple[Event]] | list[Event]:
    """LIB-EVT-08. Returns a statement, or a list when ``q`` needs the normalization of LIB-COM-30."""
    stmt = sa.select(Event).order_by(*queries.EVENT_ORDER)
    if not include_drafts:
        stmt = stmt.where(Event.status != "draft")
    if branch_id is not None:
        stmt = stmt.where(Event.branch_id == branch_id)
    if kind is not None:
        stmt = stmt.where(Event.kind == kind)
    if status is not None:
        stmt = stmt.where(Event.status == status)
    if first is not None:
        stmt = stmt.where(Event.date >= first)
    if last is not None:
        stmt = stmt.where(Event.date <= last)
    if series_id is not None:
        stmt = stmt.where(Event.series_id == series_id)
    needle = normalize(q.strip()) if q is not None else ""
    if not needle:
        return stmt
    return [e for e in db.scalars(stmt) if needle in normalize(e.title)]
