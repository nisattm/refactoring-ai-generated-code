"""Holds: cancelling and moving the queue (LIB-DIG-25, LIB-DIG-26), and closing what a deactivation ends."""

from __future__ import annotations

import datetime
from collections.abc import Iterable

from sqlalchemy.orm import Session

from lms.core.timeutil import format_datetime
from lms.digital import state
from lms.digital.models import DigitalHold, DigitalResource, DigitalSession
from lms.digital.rules import CANCEL_MEMBER_REQUEST, HOLD_KEEP, HOLD_WAITING
from lms.notifications.service import notify_digital


def cancel_hold(
    db: Session, now: datetime.datetime, actor_id: int | None, hold: DigitalHold, reason: str
) -> DigitalHold:
    """Set a ``waiting`` or ``ready`` hold to ``cancelled``; the member is told unless they asked for it."""
    hold.mark_cancelled(now, reason)
    state.audit(
        db,
        now,
        actor_id,
        "digital_hold_cancelled",
        ("digital_hold", hold.id),
        resource_id=hold.resource_id,
        member_id=hold.member_id,
        reason=reason,
    )
    if reason != CANCEL_MEMBER_REQUEST:
        resource = state.get_resource_or_404(db, hold.resource_id)
        notify_digital(
            db,
            now,
            hold.member_id,
            "digital_hold_cancelled",
            f'Your hold on "{resource.title}" was cancelled ({reason}).',
            digital_hold_id=hold.id,
        )
    return hold


def cancel_active_holds(
    db: Session, now: datetime.datetime, actor_id: int | None, holds: Iterable[DigitalHold], reason: str
) -> list[DigitalHold]:
    """Cancel every hold of ``holds`` for ``reason``; returns the cancelled holds."""
    cancelled = list(holds)
    for hold in cancelled:
        cancel_hold(db, now, actor_id, hold, reason)
    return cancelled


def close_open_sessions(sessions: Iterable[DigitalSession], now: datetime.datetime) -> None:
    """Close every session of ``sessions``."""
    for session in list(sessions):
        session.close(now)


def _next_waiting_hold(db: Session, resource_id: int) -> DigitalHold | None:
    stmt = state.hold_queue_stmt(DigitalHold.resource_id == resource_id, DigitalHold.status == HOLD_WAITING)
    return db.scalars(stmt).first()


def _make_ready(
    db: Session, now: datetime.datetime, actor_id: int | None, resource: DigitalResource, hold: DigitalHold
) -> None:
    ready_until = hold.mark_ready(now, HOLD_KEEP)
    db.flush()
    state.audit(
        db,
        now,
        actor_id,
        "digital_hold_ready",
        ("digital_hold", hold.id),
        resource_id=resource.id,
        member_id=hold.member_id,
        ready_until=format_datetime(ready_until),
    )
    notify_digital(
        db,
        now,
        hold.member_id,
        "digital_hold_ready",
        f'Your hold on "{resource.title}" is ready. Borrow it by {format_datetime(ready_until)}.',
        digital_hold_id=hold.id,
    )


def move_queue(db: Session, now: datetime.datetime, actor_id: int | None, resource: DigitalResource) -> int:
    """LIB-DIG-26: returns the number of holds that became ``ready``."""
    if not resource.is_active or resource.kind != "ebook":
        return 0
    free = (
        state.capacity_at(db, resource.id, now)
        - state.active_loan_count(db, resource.id, now)
        - state.kept_copy_count(db, resource.id, now)
    )
    moved = 0
    while moved < free:
        hold = _next_waiting_hold(db, resource.id)
        if hold is None:
            break
        _make_ready(db, now, actor_id, resource, hold)
        moved += 1
    return moved
