"""Eligibility, double-booking and quota checks of a room booking (LIB-ROOM-12 to LIB-ROOM-15)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

from sqlalchemy.orm import Session

from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.fines import service as fines
from lms.members.models import Member
from lms.rooms.models import Room
from lms.rooms.queries import bans_in_force, future_organized_count, overlapping_active_of_members, quota_minutes
from lms.rooms.rules import DEBT_BLOCK, ROOM_RULES, format_hours, week_start


def booking_error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def _total_debt(db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date]):  # noqa: ANN202
    return fines.outstanding_fees(db, member_id) + fines.accrued_late_fees(db, member_id, now, holidays)


def check_organizer(
    db: Session,
    organizer: Member,
    now: datetime.datetime,
    day: datetime.date,
    holidays: Container[datetime.date],
) -> None:
    """Steps (3) to (7) of LIB-ROOM-12."""
    if organizer.status == "passive":
        raise booking_error("MEMBER_PASSIVE", "The member is passive")
    if day > organizer.valid_until:
        raise booking_error("MEMBERSHIP_EXPIRED", "The membership is not valid on the booking date")
    if organizer.membership_type == "guest":
        raise booking_error("ROOM_NOT_ALLOWED_FOR_TYPE", "Guests cannot book study rooms")
    bans = bans_in_force(db, organizer.id, now.date(), day)
    if bans:
        raise booking_error(
            "MEMBER_BANNED_FROM_ROOMS",
            "The member is banned from study rooms",
            ends_on=max(b.ends_on for b in bans).isoformat(),
        )
    debt = _total_debt(db, organizer.id, now, holidays)
    if debt >= DEBT_BLOCK:
        raise booking_error(
            "MEMBER_BLOCKED_BY_DEBT", "The member's debt blocks bookings", total_debt=format_amount(debt)
        )


def _eligibility_problem(db: Session, member: Member, day: datetime.date) -> str | None:
    """LIB-ROOM-13 (e): the code that applies to a participant, if any."""
    if member.status == "passive":
        return "MEMBER_PASSIVE"
    if member.membership_type == "guest":
        return "ROOM_NOT_ALLOWED_FOR_TYPE"
    if day > member.valid_until:
        return "MEMBERSHIP_EXPIRED"
    if bans_in_force(db, member.id, day):
        return "MEMBER_BANNED_FROM_ROOMS"
    return None


def check_participants(db: Session, room: Room, participants: list[Member], day: datetime.date) -> None:
    """LIB-ROOM-13 (a), (c), (d), (e); (b) is the existence check done before."""
    if room.kind == "individual" and participants:
        raise booking_error("PARTICIPANTS_NOT_ALLOWED", "An individual room cannot have participants")
    persons = 1 + len(participants)
    if persons < room.min_participants:
        raise booking_error(
            "NOT_ENOUGH_PARTICIPANTS", "Not enough participants", min_participants=room.min_participants
        )
    if persons > room.capacity:
        raise booking_error("ROOM_CAPACITY_EXCEEDED", "The room capacity is exceeded", capacity=room.capacity)
    for member in sorted(participants, key=lambda m: m.id):
        problem = _eligibility_problem(db, member, day)
        if problem is not None:
            raise booking_error(
                "PARTICIPANT_NOT_ELIGIBLE",
                "A participant is not eligible",
                member_id=member.id,
                reason=problem,
            )


def check_double_booking(
    db: Session,
    now: datetime.datetime,
    member_ids: list[int],
    day: datetime.date,
    start: datetime.time,
    end: datetime.time,
    exclude_booking_id: int | None = None,
) -> None:
    """Step (14): the smallest member id that has another overlapping active booking."""
    if not member_ids:
        return
    clashing = overlapping_active_of_members(db, member_ids, day, start, end, now, exclude_booking_id=exclude_booking_id)
    busy = {m for b in clashing for m in b.person_ids}
    candidates = sorted(m for m in member_ids if m in busy)
    if candidates:
        raise booking_error(
            "MEMBER_DOUBLE_BOOKED", "A person already has an overlapping booking", member_id=candidates[0]
        )


def check_quotas(
    db: Session,
    now: datetime.datetime,
    persons: list[Member],
    organizer_id: int | None,
    day: datetime.date,
    minutes: int,
) -> None:
    """LIB-ROOM-15 with the new booking included; ``organizer_id`` is None when no organizer is checked."""
    first = week_start(day)
    last = first + datetime.timedelta(days=6)
    for member in sorted(persons, key=lambda m: m.id):
        rules = ROOM_RULES[member.membership_type]
        used_day = quota_minutes(db, member.id, day, day) + minutes
        if used_day > rules.daily_hours * 60:
            raise booking_error(
                "DAILY_ROOM_QUOTA_EXCEEDED",
                "The daily room quota is exceeded",
                member_id=member.id,
                limit=format_hours(rules.daily_hours * 60),
                used=format_hours(used_day),
            )
        used_week = quota_minutes(db, member.id, first, last) + minutes
        if used_week > rules.weekly_hours * 60:
            raise booking_error(
                "WEEKLY_ROOM_QUOTA_EXCEEDED",
                "The weekly room quota is exceeded",
                member_id=member.id,
                limit=format_hours(rules.weekly_hours * 60),
                used=format_hours(used_week),
            )
        if member.id == organizer_id:
            used_count = future_organized_count(db, member.id, now) + 1
            if used_count > rules.future_limit:
                raise booking_error(
                    "ROOM_BOOKING_LIMIT_REACHED",
                    "The limit of active future bookings is reached",
                    member_id=member.id,
                    limit=rules.future_limit,
                    used=used_count,
                )
