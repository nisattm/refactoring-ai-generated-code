"""Processing (LIB-DIG-34, LIB-DIG-35) and member deactivation (LIB-DIG-37)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.timeutil import format_datetime
from lms.digital import state
from lms.digital.lending import end_loan
from lms.digital.models import DigitalHold, DigitalLoan, DigitalResource, DigitalSession
from lms.digital.queue import cancel_active_holds, close_open_sessions, move_queue
from lms.digital.rules import CANCEL_MEMBER_DEACTIVATED, DUE_SOON_WINDOW, HOLD_READY
from lms.notifications.service import digital_due_soon_sent, notify_digital


def _expire_loans(db: Session, now: datetime.datetime, actor_id: int) -> int:
    """Open loans that reached their ``due_at`` become ``expired``; returns their number."""
    finished = db.scalars(
        sa.select(DigitalLoan).where(state.finished_loan_clause(now)).order_by(DigitalLoan.due_at, DigitalLoan.id)
    )
    expired = 0
    for loan in list(finished):
        loan.mark_expired()
        state.audit(
            db,
            now,
            actor_id,
            "digital_loan_expired",
            ("digital_loan", loan.id),
            resource_id=loan.resource_id,
            member_id=loan.member_id,
        )
        title = state.get_resource_or_404(db, loan.resource_id).title
        notify_digital(
            db,
            now,
            loan.member_id,
            "digital_loan_expired",
            f'Your loan of "{title}" ended on {format_datetime(loan.due_at)}.',
            digital_loan_id=loan.id,
        )
        expired += 1
    return expired


def _expire_holds(db: Session, now: datetime.datetime, actor_id: int) -> int:
    """Ready holds past their ``ready_until`` become ``expired``; returns their number."""
    lapsed = db.scalars(
        sa.select(DigitalHold)
        .where(DigitalHold.status == HOLD_READY, DigitalHold.ready_until < now)
        .order_by(DigitalHold.ready_until, DigitalHold.id)
    )
    expired = 0
    for hold in list(lapsed):
        hold.mark_expired(now)
        state.audit(
            db,
            now,
            actor_id,
            "digital_hold_expired",
            ("digital_hold", hold.id),
            resource_id=hold.resource_id,
            member_id=hold.member_id,
        )
        title = state.get_resource_or_404(db, hold.resource_id).title
        notify_digital(
            db,
            now,
            hold.member_id,
            "digital_hold_expired",
            f'Your hold on "{title}" expired because the e-book was not borrowed in time.',
            digital_hold_id=hold.id,
        )
        expired += 1
    return expired


def _ready_holds(db: Session, now: datetime.datetime, actor_id: int) -> int:
    """Move the queue of every active resource; returns the number of holds that became ``ready``."""
    resources = db.scalars(
        sa.select(DigitalResource).where(DigitalResource.is_active.is_(True)).order_by(DigitalResource.id)
    )
    return sum(move_queue(db, now, actor_id, resource) for resource in list(resources))


def _notify_due_soon(db: Session, now: datetime.datetime) -> int:
    """Tell the members whose loan is due within the window and who were not told yet; returns the number."""
    soon = db.scalars(
        sa.select(DigitalLoan)
        .where(state.active_loan_clause(now), DigitalLoan.due_at <= now + DUE_SOON_WINDOW)
        .order_by(DigitalLoan.due_at, DigitalLoan.id)
    )
    notified = 0
    for loan in list(soon):
        if digital_due_soon_sent(db, loan.id):
            continue
        title = state.get_resource_or_404(db, loan.resource_id).title
        notify_digital(
            db,
            now,
            loan.member_id,
            "digital_loan_due_soon",
            f'Your loan of "{title}" is due at {format_datetime(loan.due_at)}.',
            digital_loan_id=loan.id,
        )
        notified += 1
    return notified


def process(db: Session, now: datetime.datetime, actor: User) -> tuple[int, int, int, int]:
    """LIB-DIG-35: returns ``(expired_loans, expired_holds, holds_ready, due_soon_notices)``."""
    expired_loans = _expire_loans(db, now, actor.id)
    expired_holds = _expire_holds(db, now, actor.id)
    holds_ready = _ready_holds(db, now, actor.id)
    due_soon = _notify_due_soon(db, now)
    state.audit(
        db,
        now,
        actor.id,
        "digital_processed",
        ("digital", None),
        expired_loans=expired_loans,
        expired_holds=expired_holds,
        holds_ready=holds_ready,
        due_soon_notices=due_soon,
    )
    return expired_loans, expired_holds, holds_ready, due_soon


def on_member_deactivated(db: Session, now: datetime.datetime, actor_id: int | None, member_id: int) -> None:
    """LIB-DIG-37."""
    affected: set[int] = set()
    loans = db.scalars(
        sa.select(DigitalLoan)
        .where(DigitalLoan.member_id == member_id, state.active_loan_clause(now))
        .order_by(DigitalLoan.id)
    )
    for loan in list(loans):
        end_loan(db, now, actor_id, loan)
        affected.add(loan.resource_id)
    holds = db.scalars(state.active_hold_stmt(DigitalHold.member_id == member_id))
    cancelled = cancel_active_holds(db, now, actor_id, holds, CANCEL_MEMBER_DEACTIVATED)
    affected.update(hold.resource_id for hold in cancelled)
    sessions = db.scalars(
        sa.select(DigitalSession).where(DigitalSession.member_id == member_id, state.open_session_clause(now))
    )
    close_open_sessions(sessions, now)
    for resource_id in sorted(affected):
        move_queue(db, now, actor_id, state.get_resource_or_404(db, resource_id))
