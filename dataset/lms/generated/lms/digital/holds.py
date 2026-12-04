"""Holds (LIB-DIG-22 to LIB-DIG-27)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.digital import state
from lms.digital.models import DigitalHold, DigitalResource
from lms.digital.queue import cancel_hold, move_queue
from lms.digital.rules import CANCEL_MEMBER_REQUEST, CANCEL_STAFF_REQUEST, DIGITAL_RULES, HOLD_READY, HOLD_WAITING
from lms.members.models import Member


def get_hold_or_404(db: Session, hold_id: int) -> DigitalHold:
    return state.get_or_404(db, DigitalHold, hold_id, "digital_hold")


def place_hold(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    resource: DigitalResource,
    member: Member,
) -> DigitalHold:
    """LIB-DIG-22, LIB-DIG-23."""
    state.require_ebook(resource)
    state.check_member_and_resource(db, now, holidays, resource, member)
    loan_id = state.open_loan_id(db, member.id, resource.id, now)
    if loan_id is not None:
        raise state.error("ALREADY_BORROWED", "The member has already borrowed this e-book", loan_id=loan_id)
    if state.current_hold(db, member.id, resource.id, now) is not None:
        raise state.error("DUPLICATE_HOLD", "The member already has a hold on this e-book")
    limit = DIGITAL_RULES[member.membership_type].holds
    if state.member_holds(db, member.id, now) >= limit:
        raise state.error("DIGITAL_HOLD_LIMIT_REACHED", "The member has reached the hold limit", limit=limit)
    if state.capacity_at(db, resource.id, now) == 0:
        raise state.error("NO_ACTIVE_LICENSE", "The resource has no active license")
    if state.free_copies(db, resource.id, now) > 0:
        raise state.error("HOLD_NOT_NEEDED", "A copy is available: borrow it now")
    hold = DigitalHold(resource_id=resource.id, member_id=member.id, status=HOLD_WAITING, created_at=now)
    db.add(hold)
    db.flush()
    state.audit(
        db,
        now,
        actor.id,
        "digital_hold_created",
        ("digital_hold", hold.id),
        resource_id=resource.id,
        member_id=member.id,
    )
    return hold


def cancel(db: Session, now: datetime.datetime, actor: User, hold: DigitalHold, *, by_member: bool) -> DigitalHold:
    """LIB-DIG-25."""
    if not hold.is_active(now):
        raise state.error("HOLD_NOT_ACTIVE", "The hold is not active", status=hold.status)
    was_ready = hold.status == HOLD_READY
    cancel_hold(db, now, actor.id, hold, CANCEL_MEMBER_REQUEST if by_member else CANCEL_STAFF_REQUEST)
    if was_ready:
        resource = state.get_resource_or_404(db, hold.resource_id)
        move_queue(db, now, actor.id, resource)
    return hold


def resource_hold_stmt(resource_id: int, status: str) -> sa.Select[tuple[DigitalHold]]:
    """LIB-DIG-24."""
    return state.hold_queue_stmt(DigitalHold.resource_id == resource_id, DigitalHold.status == status)


def member_hold_stmt(member_id: int, status: str | None) -> sa.Select[tuple[DigitalHold]]:
    conditions = [DigitalHold.member_id == member_id]
    if status is not None:
        conditions.append(DigitalHold.status == status)
    return state.hold_queue_stmt(*conditions)
