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
from lms.digital.queue import cancel_open_holds, move_queue
from lms.digital.rules import DUE_SOON_WINDOW
from lms.notifications.service import digital_due_soon_sent, notify_digital


def _title(db: Session, resource_id: int) -> str:
    return state.get_resource_or_404(db, resource_id).title


def _expire_loans(db: Session, now: datetime.datetime, actor_id: int) -> int:
    """Open loans past their ``due_at`` become ``expired``; the member is told."""
    finished = db.scalars(
        sa.select(DigitalLoan)
        .where(DigitalLoan.status == "open", DigitalLoan.due_at <= now)
        .order_by(DigitalLoan.due_at, DigitalLoan.id)
    )
    expired = list(finished)
    for loan in expired:
        loan.status = "expired"
        loan.ended_at = loan.due_at
        state.audit(
            db, now, actor_id, "digital_loan_expired", "digital_loan", loan.id,
            resource_id=loan.resource_id, member_id=loan.member_id,
        )
        notify_digital(
            db,
            now,
            loan.member_id,
            "digital_loan_expired",
            f'Your loan of "{_title(db, loan.resource_id)}" ended on {format_datetime(loan.due_at)}.',
            digital_loan_id=loan.id,
        )
    return len(expired)


def _expire_holds(db: Session, now: datetime.datetime, actor_id: int) -> int:
    """Ready holds past their ``ready_until`` become ``expired``; the member is told."""
    lapsed = db.scalars(
        sa.select(DigitalHold)
        .where(DigitalHold.status == "ready", DigitalHold.ready_until < now)
        .order_by(DigitalHold.ready_until, DigitalHold.id)
    )
    expired = list(lapsed)
    for hold in expired:
        hold.status = "expired"
        hold.closed_at = now
        state.audit(
            db, now, actor_id, "digital_hold_expired", "digital_hold", hold.id,
            resource_id=hold.resource_id, member_id=hold.member_id,
        )
        notify_digital(
            db,
            now,
            hold.member_id,
            "digital_hold_expired",
            f'Your hold on "{_title(db, hold.resource_id)}" expired because the e-book was not borrowed in time.',
            digital_hold_id=hold.id,
        )
    return len(expired)


def _move_all_queues(db: Session, now: datetime.datetime, actor_id: int) -> int:
    """Run the queue of every active resource; returns the number of holds that became ``ready``."""
    stmt = sa.select(DigitalResource).where(DigitalResource.is_active.is_(True)).order_by(DigitalResource.id)
    return sum(move_queue(db, now, actor_id, resource) for resource in list(db.scalars(stmt)))


def _notify_due_soon(db: Session, now: datetime.datetime) -> int:
    """One notice for each active loan that is due within the window and has none yet."""
    soon = db.scalars(
        sa.select(DigitalLoan)
        .where(*state.active_loan_clauses(now), DigitalLoan.due_at <= now + DUE_SOON_WINDOW)
        .order_by(DigitalLoan.due_at, DigitalLoan.id)
    )
    notices = 0
    for loan in list(soon):
        if digital_due_soon_sent(db, loan.id):
            continue
        notify_digital(
            db,
            now,
            loan.member_id,
            "digital_loan_due_soon",
            f'Your loan of "{_title(db, loan.resource_id)}" is due at {format_datetime(loan.due_at)}.',
            digital_loan_id=loan.id,
        )
        notices += 1
    return notices


def process(db: Session, now: datetime.datetime, actor: User) -> tuple[int, int, int, int]:
    """LIB-DIG-35: returns ``(expired_loans, expired_holds, holds_ready, due_soon_notices)``."""
    expired_loans = _expire_loans(db, now, actor.id)
    expired_holds = _expire_holds(db, now, actor.id)
    holds_ready = _move_all_queues(db, now, actor.id)
    due_soon = _notify_due_soon(db, now)
    state.audit(
        db, now, actor.id, "digital_processed", "digital", None,
        expired_loans=expired_loans, expired_holds=expired_holds, holds_ready=holds_ready, due_soon_notices=due_soon,
    )
    return expired_loans, expired_holds, holds_ready, due_soon


def on_member_deactivated(db: Session, now: datetime.datetime, actor_id: int | None, member_id: int) -> None:
    """LIB-DIG-37."""
    affected: set[int] = set()
    loans = db.scalars(
        sa.select(DigitalLoan)
        .where(DigitalLoan.member_id == member_id, *state.active_loan_clauses(now))
        .order_by(DigitalLoan.id)
    )
    for loan in list(loans):
        end_loan(db, now, actor_id, loan)
        affected.add(loan.resource_id)
    cancelled = cancel_open_holds(db, now, actor_id, "member_deactivated", DigitalHold.member_id == member_id)
    affected.update(hold.resource_id for hold in cancelled)
    sessions = db.scalars(
        sa.select(DigitalSession).where(DigitalSession.member_id == member_id, *state.open_session_clauses(now))
    )
    for session in list(sessions):
        session.closed_at = now
    for resource_id in sorted(affected):
        move_queue(db, now, actor_id, state.get_resource_or_404(db, resource_id))
