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
from lms.digital.queue import cancel_hold, move_queue
from lms.digital.rules import ACTIVE_HOLD_STATUSES, DUE_SOON_WINDOW
from lms.notifications.service import digital_due_soon_sent, notify_digital


def _title(db: Session, resource_id: int) -> str:
    return state.get_resource_or_404(db, resource_id).title


def _expire_finished_loans(db: Session, now: datetime.datetime, actor: User) -> int:
    finished = db.scalars(
        sa.select(DigitalLoan).where(DigitalLoan.finished_clause(now)).order_by(DigitalLoan.due_at, DigitalLoan.id)
    )
    expired = 0
    for loan in list(finished):
        loan.status = "expired"
        loan.ended_at = loan.due_at
        state.audit(
            db,
            now,
            actor.id,
            "digital_loan_expired",
            "digital_loan",
            loan.id,
            resource_id=loan.resource_id,
            member_id=loan.member_id,
        )
        notify_digital(
            db,
            now,
            loan.member_id,
            "digital_loan_expired",
            f'Your loan of "{_title(db, loan.resource_id)}" ended on {format_datetime(loan.due_at)}.',
            digital_loan_id=loan.id,
        )
        expired += 1
    return expired


def _expire_lapsed_holds(db: Session, now: datetime.datetime, actor: User) -> int:
    lapsed = db.scalars(
        sa.select(DigitalHold)
        .where(DigitalHold.status == "ready", DigitalHold.ready_until < now)
        .order_by(DigitalHold.ready_until, DigitalHold.id)
    )
    expired = 0
    for hold in list(lapsed):
        hold.status = "expired"
        hold.closed_at = now
        state.audit(
            db,
            now,
            actor.id,
            "digital_hold_expired",
            "digital_hold",
            hold.id,
            resource_id=hold.resource_id,
            member_id=hold.member_id,
        )
        notify_digital(
            db,
            now,
            hold.member_id,
            "digital_hold_expired",
            f'Your hold on "{_title(db, hold.resource_id)}" expired because the e-book was not borrowed in time.',
            digital_hold_id=hold.id,
        )
        expired += 1
    return expired


def _advance_queues(db: Session, now: datetime.datetime, actor: User) -> int:
    resources = db.scalars(
        sa.select(DigitalResource).where(DigitalResource.is_active.is_(True)).order_by(DigitalResource.id)
    )
    return sum(move_queue(db, now, actor.id, resource) for resource in list(resources))


def _notify_due_soon(db: Session, now: datetime.datetime) -> int:
    soon = db.scalars(
        sa.select(DigitalLoan)
        .where(DigitalLoan.active_clause(now), DigitalLoan.due_at <= now + DUE_SOON_WINDOW)
        .order_by(DigitalLoan.due_at, DigitalLoan.id)
    )
    notified = 0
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
        notified += 1
    return notified


def process(db: Session, now: datetime.datetime, actor: User) -> tuple[int, int, int, int]:
    """LIB-DIG-35: returns ``(expired_loans, expired_holds, holds_ready, due_soon_notices)``."""
    expired_loans = _expire_finished_loans(db, now, actor)
    expired_holds = _expire_lapsed_holds(db, now, actor)
    holds_ready = _advance_queues(db, now, actor)
    due_soon = _notify_due_soon(db, now)
    state.audit(
        db,
        now,
        actor.id,
        "digital_processed",
        "digital",
        None,
        expired_loans=expired_loans,
        expired_holds=expired_holds,
        holds_ready=holds_ready,
        due_soon_notices=due_soon,
    )
    return expired_loans, expired_holds, holds_ready, due_soon


def _end_member_loans(db: Session, now: datetime.datetime, actor_id: int | None, member_id: int) -> set[int]:
    """End the member's active loans; the result is the set of affected resources."""
    loans = db.scalars(
        sa.select(DigitalLoan)
        .where(DigitalLoan.member_id == member_id, DigitalLoan.active_clause(now))
        .order_by(DigitalLoan.id)
    )
    affected: set[int] = set()
    for loan in list(loans):
        end_loan(db, now, actor_id, loan)
        affected.add(loan.resource_id)
    return affected


def _cancel_member_holds(db: Session, now: datetime.datetime, actor_id: int | None, member_id: int) -> set[int]:
    """Cancel the member's waiting and ready holds; the result is the set of affected resources."""
    holds = db.scalars(
        sa.select(DigitalHold)
        .where(DigitalHold.member_id == member_id, DigitalHold.status.in_(ACTIVE_HOLD_STATUSES))
        .order_by(*state.HOLD_QUEUE_ORDER)
    )
    affected: set[int] = set()
    for hold in list(holds):
        cancel_hold(db, now, actor_id, hold, "member_deactivated")
        affected.add(hold.resource_id)
    return affected


def _close_member_sessions(db: Session, now: datetime.datetime, member_id: int) -> None:
    sessions = db.scalars(
        sa.select(DigitalSession).where(DigitalSession.member_id == member_id, DigitalSession.open_clause(now))
    )
    for session in sessions:
        session.closed_at = now


def on_member_deactivated(db: Session, now: datetime.datetime, actor_id: int | None, member_id: int) -> None:
    """LIB-DIG-37."""
    affected = _end_member_loans(db, now, actor_id, member_id)
    affected |= _cancel_member_holds(db, now, actor_id, member_id)
    _close_member_sessions(db, now, member_id)
    for resource_id in sorted(affected):
        move_queue(db, now, actor_id, state.get_resource_or_404(db, resource_id))
