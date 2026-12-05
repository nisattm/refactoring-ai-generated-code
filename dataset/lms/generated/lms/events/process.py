"""Processing of events: no-shows, completion and reminders (LIB-EVT-33)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.events import queries
from lms.events.bans import apply_no_show_ban
from lms.events.lifecycle import event_label, mark_cancelled
from lms.events.models import Event
from lms.events.rules import REMINDER_WINDOW
from lms.notifications.service import event_reminder_sent, notify_event


def _published_events(db: Session, *conditions: sa.ColumnElement[bool]) -> list[Event]:
    stmt = (
        sa.select(Event)
        .where(Event.status == "published", *conditions)
        .order_by(Event.date, Event.start_time, Event.id)
    )
    return list(db.scalars(stmt))


def _complete_events(db: Session, now: datetime.datetime, actor: User) -> tuple[list[Event], int, list[int]]:
    """Complete the published events that have ended: ``registered`` becomes ``no_show``, ``waitlisted`` is
    cancelled. Returns the ended events, the number of no-shows and the members with a no-show."""
    ended = [e for e in _published_events(db, Event.date <= now.date()) if e.end_at < now]
    no_shows = 0
    members: list[int] = []
    for event in ended:
        event.status = "completed"
        for reg in queries.active_registrations(db, event.id):
            if reg.status != "registered":
                mark_cancelled(db, now, actor, reg, "event_cancelled")
                continue
            reg.status = "no_show"
            no_shows += 1
            if reg.member_id not in members:
                members.append(reg.member_id)
            record(
                db,
                at=now,
                event="event_no_show",
                actor_user_id=actor.id,
                entity_type="event_registration",
                entity_id=reg.id,
                details={"event_id": event.id, "member_id": reg.member_id},
            )
    return ended, no_shows, members


def _send_reminders(db: Session, now: datetime.datetime) -> int:
    """One reminder per ``registered`` registration of an event starting within the reminder window."""
    reminders = 0
    soon = _published_events(db, Event.date >= now.date(), Event.date <= (now + REMINDER_WINDOW).date())
    for event in soon:
        if not now < event.start_at <= now + REMINDER_WINDOW:
            continue
        for reg in queries.registered_for_event(db, event.id):
            if event_reminder_sent(db, reg.id):
                continue
            notify_event(
                db,
                now,
                reg.member_id,
                "event_reminder",
                f"Reminder: you are registered for {event_label(event)}.",
                event_id=event.id,
                event_registration_id=reg.id,
            )
            reminders += 1
    return reminders


def process(db: Session, now: datetime.datetime, actor: User) -> tuple[int, int, int, int]:
    """Returns ``(completed_events, no_shows, bans, reminders)``."""
    ended, no_shows, members = _complete_events(db, now, actor)
    db.flush()

    bans = sum(1 for member_id in members if apply_no_show_ban(db, now, actor, member_id) is not None)
    reminders = _send_reminders(db, now)

    record(
        db,
        at=now,
        event="events_processed",
        actor_user_id=actor.id,
        entity_type="event",
        entity_id=None,
        details={"completed_events": len(ended), "no_shows": no_shows, "bans": bans, "reminders": reminders},
    )
    return len(ended), no_shows, bans, reminders
