"""Processing of events: no-shows, completion and reminders (LIB-EVT-33)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.events import queries
from lms.events.bans import apply_no_show_ban
from lms.events.common import audit
from lms.events.lifecycle import event_label, mark_cancelled
from lms.events.models import ACTIVE_REGISTRATION_STATUSES, Event
from lms.events.rules import REMINDER_WINDOW
from lms.notifications.service import event_reminder_sent, notify_event


def _complete_ended_events(db: Session, now: datetime.datetime, actor: User) -> tuple[list[Event], int, list[int]]:
    """Complete the published events that are over: registered members become ``no_show``, waitlisted ones are
    cancelled. Returns the events, the number of no-shows and the ids of the no-show members (first seen first)."""
    ended = [
        e
        for e in db.scalars(
            sa.select(Event)
            .where(Event.status == "published", Event.date <= now.date())
            .order_by(Event.date, Event.start_time, Event.id)
        )
        if e.end_at < now
    ]
    no_shows = 0
    members: dict[int, None] = {}
    for event in ended:
        event.status = "completed"
        for reg in queries.registrations_with_status(db, event.id, *ACTIVE_REGISTRATION_STATUSES):
            if reg.status == "registered":
                reg.status = "no_show"
                no_shows += 1
                members.setdefault(reg.member_id)
                audit(
                    db,
                    now,
                    actor.id,
                    "event_no_show",
                    "event_registration",
                    reg.id,
                    {"event_id": event.id, "member_id": reg.member_id},
                )
            else:
                mark_cancelled(db, now, actor, reg, "event_cancelled")
    db.flush()
    return ended, no_shows, list(members)


def _send_reminders(db: Session, now: datetime.datetime) -> int:
    """Remind the registered members of the events starting within the reminder window; returns the count."""
    reminders = 0
    soon = db.scalars(
        sa.select(Event)
        .where(
            Event.status == "published",
            Event.date >= now.date(),
            Event.date <= (now + REMINDER_WINDOW).date(),
        )
        .order_by(Event.date, Event.start_time, Event.id)
    ).all()
    for event in soon:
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
            reminders += 1
    return reminders


def process(db: Session, now: datetime.datetime, actor: User) -> tuple[int, int, int, int]:
    """Returns ``(completed_events, no_shows, bans, reminders)``."""
    ended, no_shows, members = _complete_ended_events(db, now, actor)
    bans = sum(1 for member_id in members if apply_no_show_ban(db, now, actor, member_id) is not None)
    reminders = _send_reminders(db, now)
    audit(
        db,
        now,
        actor.id,
        "events_processed",
        "event",
        None,
        {"completed_events": len(ended), "no_shows": no_shows, "bans": bans, "reminders": reminders},
    )
    return len(ended), no_shows, bans, reminders
