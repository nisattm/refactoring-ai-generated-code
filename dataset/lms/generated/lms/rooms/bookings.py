"""Room bookings (LIB-ROOM-10 to LIB-ROOM-30, LIB-ROOM-42)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.calendar import add_working_days, is_working_day
from lms.core.clock import LOCAL_TZ
from lms.core.errors import NotFound, ValidationFailed, reference_not_found
from lms.events.queries import room_event_conflict
from lms.fines import service as fines
from lms.members.models import Member
from lms.notifications.service import notify_room, room_reminder_sent
from lms.rooms.bans import apply_incident_ban
from lms.rooms.checks import (
    booking_error,
    check_double_booking,
    check_organizer,
    check_participants,
    check_quotas,
)
from lms.rooms.lifecycle import booking_label, cancel_booking, remove_participant
from lms.rooms.models import Room, RoomBooking, RoomBookingParticipant
from lms.rooms.queries import (
    active_bookings_of_room,
    involving,
    is_due_no_show,
    room_of,
)
from lms.rooms.rules import (
    CHECK_IN_EARLY,
    HALF_HOUR,
    LATE_CANCELLATION_WINDOW,
    NO_SHOW_FEE,
    NO_SHOW_GRACE,
    ROOM_RULES,
    minutes_between,
    overlaps,
)
from lms.rooms.schemas import format_time
from lms.staff.schedule import has_closure_on

_BOOKING_ORDER = (RoomBooking.date, RoomBooking.start_time, RoomBooking.id)


def get_booking_or_404(db: Session, booking_id: int) -> RoomBooking:
    booking = db.get(RoomBooking, booking_id)
    if booking is None:
        raise NotFound(
            f"Room booking {booking_id} does not exist", details={"resource": "room_booking", "id": booking_id}
        )
    return booking


def _member_or_404(db: Session, field: str, member_id: int) -> Member:
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found(field, member_id)
    return member


def _participants_or_404(db: Session, participant_ids: list[int]) -> list[Member]:
    return [_member_or_404(db, "participant_ids", pid) for pid in participant_ids]


def _require_changeable(booking: RoomBooking, now: datetime.datetime) -> None:
    """LIB-ROOM-20, LIB-ROOM-21: only a ``booked`` booking that has not started can be changed."""
    if booking.status != "booked" or booking.start_at <= now:
        raise booking_error("BOOKING_NOT_CHANGEABLE", "The booking cannot be changed", status=booking.status)


def _notify_added(db: Session, now: datetime.datetime, booking: RoomBooking, room: Room, member_ids: list[int]) -> None:
    message = f"You were added to a room booking for {booking_label(room, booking)}."
    for member_id in member_ids:
        notify_room(db, now, member_id, "room_participant_added", message, room_booking_id=booking.id)


# --- create, change ------------------------------------------------------------------------


def create_booking(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor: User,
    *,
    room_id: int,
    organizer_id: int,
    day: datetime.date,
    start: datetime.time,
    end: datetime.time,
    participant_ids: list[int],
    purpose: str,
) -> RoomBooking:
    """LIB-ROOM-10 to LIB-ROOM-17."""
    room = db.get(Room, room_id)
    if room is None:
        raise reference_not_found("room_id", room_id)
    organizer = _member_or_404(db, "member_id", organizer_id)
    participants = _participants_or_404(db, participant_ids)

    today = now.date()
    branch = db.get(Branch, room.branch_id)
    assert branch is not None
    if not branch.is_active:
        raise booking_error("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", id=branch.id)
    if not room.is_active:
        raise booking_error("ROOM_INACTIVE", "The room is inactive", id=room.id)
    check_organizer(db, organizer, now, day, holidays)
    if not is_working_day(day, holidays) or has_closure_on(db, branch.id, day):
        raise booking_error("ROOM_CLOSED", "The library is closed on this date")
    if start < room.opens_at or end > room.closes_at:
        raise booking_error(
            "OUTSIDE_ROOM_HOURS",
            "The interval is outside the opening hours of the room",
            opens_at=format_time(room.opens_at),
            closes_at=format_time(room.closes_at),
        )
    if datetime.datetime.combine(day, start, LOCAL_TZ) <= now:
        raise booking_error("BOOKING_IN_PAST", "The booking starts in the past")
    ahead = ROOM_RULES[organizer.membership_type].ahead_days
    assert ahead is not None
    latest = today + datetime.timedelta(days=ahead)
    if day > latest:
        raise booking_error("BOOKING_TOO_FAR_AHEAD", "The date is too far ahead", latest_date=latest.isoformat())
    check_participants(db, room, participants, day)
    for other in active_bookings_of_room(db, room.id, day, now):
        if overlaps(start, end, other.start_time, other.end_time):
            raise booking_error("ROOM_ALREADY_BOOKED", "The room is already booked", booking_id=other.id)
    event = room_event_conflict(db, room.id, day, start, end)  # LIB-EVT-11
    if event is not None:
        raise booking_error("ROOM_ALREADY_BOOKED", "The room is used by an event", event_id=event.id)
    persons = [organizer, *participants]
    check_double_booking(db, now, [m.id for m in persons], day, start, end)
    check_quotas(db, now, persons, organizer.id, day, minutes_between(start, end))

    booking = RoomBooking(
        room_id=room.id,
        member_id=organizer.id,
        date=day,
        start_time=start,
        end_time=end,
        status="booked",
        purpose=purpose,
        created_at=now,
        created_by=actor.id,
        participants=[RoomBookingParticipant(member_id=p.id) for p in participants],
    )
    db.add(booking)
    db.flush()
    record(
        db,
        at=now,
        event="room_booking_created",
        actor_user_id=actor.id,
        entity_type="room_booking",
        entity_id=booking.id,
        details={
            "room_id": room.id,
            "member_id": organizer.id,
            "participant_ids": booking.participant_ids,
            "date": day.isoformat(),
            "start_time": format_time(start),
            "end_time": format_time(end),
            "purpose": purpose,
        },
    )
    _notify_added(db, now, booking, room, booking.participant_ids)
    return booking


def update_booking(
    db: Session, now: datetime.datetime, actor: User, booking: RoomBooking, fields: dict[str, Any]
) -> RoomBooking:
    """LIB-ROOM-20."""
    new_ids: list[int] | None = fields.get("participant_ids")
    if new_ids is not None and booking.member_id in new_ids:
        raise ValidationFailed.single("participant_ids", "the organizer cannot be a participant")
    members = _participants_or_404(db, new_ids) if new_ids is not None else []
    _require_changeable(booking, now)

    room = room_of(db, booking)
    old = {"participant_ids": booking.participant_ids, "purpose": booking.purpose}
    added: list[int] = []
    if new_ids is not None:
        check_participants(db, room, members, booking.date)
        added = sorted(set(new_ids) - set(booking.participant_ids))
        if added:
            added_members = [m for m in members if m.id in added]
            check_double_booking(
                db, now, added, booking.date, booking.start_time, booking.end_time, exclude_booking_id=booking.id
            )
            check_quotas(db, now, added_members, None, booking.date, booking.duration_minutes)
        keep = set(new_ids)
        booking.participants = [p for p in booking.participants if p.member_id in keep] + [
            RoomBookingParticipant(member_id=m) for m in added
        ]
    if "purpose" in fields and fields["purpose"] is not None:
        booking.purpose = fields["purpose"]
    db.flush()
    diff = changes(old, {"participant_ids": booking.participant_ids, "purpose": booking.purpose})
    if diff:
        record(
            db,
            at=now,
            event="room_booking_updated",
            actor_user_id=actor.id,
            entity_type="room_booking",
            entity_id=booking.id,
            details=diff,
        )
    _notify_added(db, now, booking, room, added)
    return booking


def leave_booking(db: Session, now: datetime.datetime, actor: User, booking: RoomBooking, member_id: int) -> RoomBooking:
    """LIB-ROOM-21; the caller has checked that the member is a participant."""
    _require_changeable(booking, now)
    remove_participant(db, now, actor.id, booking, member_id)
    return booking


# --- cancel, check-in, check-out -----------------------------------------------------------


def cancel(db: Session, now: datetime.datetime, actor: User, booking: RoomBooking, *, by_organizer: bool) -> RoomBooking:
    """LIB-ROOM-22 to LIB-ROOM-25."""
    if booking.status != "booked" or is_due_no_show(booking, now):
        raise booking_error("BOOKING_NOT_ACTIVE", "The booking is not active", status=booking.status)
    late = by_organizer and booking.start_at - now < LATE_CANCELLATION_WINDOW
    cancel_booking(db, now, actor.id, booking, "member_request" if by_organizer else "staff_request", late=late)
    if late:
        apply_incident_ban(db, now, actor.id, booking.member_id)
    return booking


def check_in(db: Session, now: datetime.datetime, actor: User, booking: RoomBooking) -> RoomBooking:
    """LIB-ROOM-27."""
    if booking.status != "booked":
        raise booking_error("BOOKING_NOT_ACTIVE", "The booking is not active", status=booking.status)
    earliest = booking.start_at - CHECK_IN_EARLY
    if now < earliest:
        raise booking_error(
            "CHECK_IN_TOO_EARLY",
            "Check-in is not open yet",
            earliest=earliest.astimezone(LOCAL_TZ).isoformat(),
        )
    if now > booking.start_at + NO_SHOW_GRACE:
        raise booking_error("CHECK_IN_TOO_LATE", "The booking is due as a no-show")
    booking.status = "checked_in"
    booking.checked_in_at = now
    record(
        db,
        at=now,
        event="room_checked_in",
        actor_user_id=actor.id,
        entity_type="room_booking",
        entity_id=booking.id,
        details={"member_id": booking.member_id},
    )
    return booking


def _round_up_half_hour(moment: datetime.datetime) -> datetime.datetime:
    base = moment.replace(minute=0, second=0, microsecond=0)
    elapsed = moment - base
    steps = -(-elapsed // HALF_HOUR)  # ceiling division of timedeltas
    return base + steps * HALF_HOUR


def check_out(db: Session, now: datetime.datetime, actor: User, booking: RoomBooking) -> RoomBooking:
    """LIB-ROOM-29."""
    if booking.status != "checked_in":
        raise booking_error("BOOKING_NOT_ACTIVE", "The booking is not checked in", status=booking.status)
    old_end = booking.end_at
    new_end = min(max(_round_up_half_hour(now), booking.start_at + HALF_HOUR), old_end)
    booking.end_time = new_end.timetz().replace(tzinfo=None)
    booking.status = "completed"
    booking.closed_at = now
    record(
        db,
        at=now,
        event="room_checked_out",
        actor_user_id=actor.id,
        entity_type="room_booking",
        entity_id=booking.id,
        details={"end_time": {"old": format_time(old_end.time()), "new": format_time(booking.end_time)}},
    )
    return booking


# --- processing, reminders -----------------------------------------------------------------


def _mark_no_show(db: Session, now: datetime.datetime, actor: User, booking: RoomBooking) -> bool:
    """LIB-ROOM-28: close a booking that is due as a no-show; True if this started an incident ban."""
    room = room_of(db, booking)
    booking.status = "no_show"
    booking.closed_at = now
    record(
        db,
        at=now,
        event="room_no_show",
        actor_user_id=actor.id,
        entity_type="room_booking",
        entity_id=booking.id,
        details={"member_id": booking.member_id, "room_id": room.id, "date": booking.date.isoformat()},
    )
    notify_room(
        db,
        now,
        booking.member_id,
        "room_no_show",
        f"You did not show up for your room booking for {booking_label(room, booking)}.",
        room_booking_id=booking.id,
    )
    fines.create_fee(
        db,
        now,
        actor,
        member_id=booking.member_id,
        loan_id=None,
        kind="no_show_fee",
        amount=NO_SHOW_FEE,
        room_booking_id=booking.id,
    )
    return apply_incident_ban(db, now, actor.id, booking.member_id) is not None


def _complete(db: Session, now: datetime.datetime, actor: User, booking: RoomBooking) -> None:
    """LIB-ROOM-30: close a checked-in booking whose end has passed."""
    booking.status = "completed"
    booking.closed_at = now
    record(
        db,
        at=now,
        event="room_booking_completed",
        actor_user_id=actor.id,
        entity_type="room_booking",
        entity_id=booking.id,
        details={"member_id": booking.member_id},
    )


def process(db: Session, now: datetime.datetime, actor: User) -> tuple[int, int, int]:
    """LIB-ROOM-28, LIB-ROOM-30, LIB-ROOM-31: returns ``(no_shows, completed, bans)``."""
    candidates = db.scalars(
        sa.select(RoomBooking)
        .where(RoomBooking.status == "booked", RoomBooking.date <= now.date())
        .order_by(*_BOOKING_ORDER)
    ).all()
    no_shows = bans = 0
    for booking in candidates:
        if booking.status != "booked" or not is_due_no_show(booking, now):
            continue
        no_shows += 1
        if _mark_no_show(db, now, actor, booking):
            bans += 1

    completed = 0
    checked_in = db.scalars(
        sa.select(RoomBooking)
        .where(RoomBooking.status == "checked_in", RoomBooking.date <= now.date())
        .order_by(*_BOOKING_ORDER)
    ).all()
    for booking in checked_in:
        if now < booking.end_at:
            continue
        completed += 1
        _complete(db, now, actor, booking)
    record(
        db,
        at=now,
        event="room_bookings_processed",
        actor_user_id=actor.id,
        entity_type="room_booking",
        entity_id=None,
        details={"no_shows": no_shows, "completed": completed, "bans": bans},
    )
    return no_shows, completed, bans


def run_reminders(db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]) -> int:
    """LIB-ROOM-42."""
    next_day = add_working_days(now.date(), 1, holidays)
    bookings = db.scalars(
        sa.select(RoomBooking)
        .where(RoomBooking.status == "booked", RoomBooking.date == next_day)
        .order_by(*_BOOKING_ORDER)
    ).all()
    count = 0
    for booking in bookings:
        room = room_of(db, booking)
        message = f"Reminder: you have a room booking for {booking_label(room, booking)}."
        for member_id in booking.person_ids:
            if room_reminder_sent(db, booking.id, member_id):
                continue
            notify_room(db, now, member_id, "room_reminder", message, room_booking_id=booking.id)
            count += 1
    record(
        db,
        at=now,
        event="room_reminders_run",
        actor_user_id=actor.id,
        entity_type="room_booking",
        entity_id=None,
        details={"room_reminders": count},
    )
    return count


# --- lists ------------------------------------------------------------------------------------


def booking_list_stmt(
    *,
    person_id: int | None = None,
    status: str | None = None,
    room_id: int | None = None,
    branch_id: int | None = None,
    first: datetime.date | None = None,
    last: datetime.date | None = None,
) -> sa.Select[tuple[RoomBooking]]:
    """LIB-ROOM-18."""
    stmt = sa.select(RoomBooking).order_by(*_BOOKING_ORDER)
    if person_id is not None:
        stmt = stmt.where(involving([person_id]))
    if status is not None:
        stmt = stmt.where(RoomBooking.status == status)
    if room_id is not None:
        stmt = stmt.where(RoomBooking.room_id == room_id)
    if branch_id is not None:
        stmt = stmt.where(RoomBooking.room_id.in_(sa.select(Room.id).where(Room.branch_id == branch_id)))
    if first is not None:
        stmt = stmt.where(RoomBooking.date >= first)
    if last is not None:
        stmt = stmt.where(RoomBooking.date <= last)
    return stmt
