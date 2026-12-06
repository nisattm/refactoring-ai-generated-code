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


def _ended_events(db: Session, now: datetime.datetime) -> list[Event]:
    """Published events that are over, in order of start."""
    candidates = db.scalars(
        sa.select(Event)
        .where(Event.status == "published", Event.date <= now.date())
        .order_by(Event.date, Event.start_time, Event.id)
    )
    return [e for e in candidates if e.end_at < now]


def _complete_event(db: Session, now: datetime.datetime, actor: User, event: Event, no_show_members: list[int]) -> int:
    """Complete the event: registered members become no-shows (appended to ``no_show_members`` once each), waitlisted
    registrations are cancelled. Returns the number of no-shows."""
    event.status = "completed"
    no_shows = 0
    for reg in queries.active_registrations(db, event.id):
        if reg.status != "registered":
            mark_cancelled(db, now, actor, reg, "event_cancelled")
            continue
        reg.status = "no_show"
        no_shows += 1
        if reg.member_id not in no_show_members:
            no_show_members.append(reg.member_id)
        record(
            db,
            at=now,
            event="event_no_show",
            actor_user_id=actor.id,
            entity_type="event_registration",
            entity_id=reg.id,
            details={"event_id": event.id, "member_id": reg.member_id},
        )
    return no_shows


def _send_reminders(db: Session, now: datetime.datetime) -> int:
    """Remind the registered members of events starting within the reminder window; returns the number sent."""
    soon = db.scalars(
        sa.select(Event)
        .where(
            Event.status == "published",
            Event.date >= now.date(),
            Event.date <= (now + REMINDER_WINDOW).date(),
        )
        .order_by(Event.date, Event.start_time, Event.id)
    )
    sent = 0
    for event in soon.all():
        if not now < event.start_at <= now + REMINDER_WINDOW:
            continue
        for reg in queries.registrations_with_status(db, event.id, "registered"):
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
            sent += 1
    return sent


def process(db: Session, now: datetime.datetime, actor: User) -> tuple[int, int, int, int]:
    """Returns ``(completed_events, no_shows, bans, reminders)``."""
    ended = _ended_events(db, now)
    no_show_members: list[int] = []
    no_shows = sum(_complete_event(db, now, actor, event, no_show_members) for event in ended)
    db.flush()

    bans = sum(1 for member_id in no_show_members if apply_no_show_ban(db, now, actor, member_id) is not None)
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
