"""Shared lookups, counts and SQL conditions of digital resources: licenses, capacity, loans, holds, sessions.

The error factory and the eligibility checks live in ``lms.digital.checks``; they stay importable from here.
"""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import NotFound
from lms.digital.checks import (  # re-exported: callers use them as ``state.<name>``
    check_member_and_resource as check_member_and_resource,
    error as error,
    require_database as require_database,
    require_ebook as require_ebook,
    total_debt as total_debt,
)
from lms.digital.models import DigitalHold, DigitalLicense, DigitalLoan, DigitalResource, DigitalSession
from lms.digital.rules import HOLD_ACTIVE_STATUSES, HOLD_READY, HOLD_WAITING, LOAN_OPEN

_Row = TypeVar("_Row")

# An audited entity: ``(entity_type, entity_id)``.
Entity = tuple[str, int | None]


# --- lookups and audit -----------------------------------------------------------------------


def get_or_404(db: Session, model: type[_Row], entity_id: int, entity: str) -> _Row:
    """The row ``entity_id`` of ``model``; ``entity`` is its name in the error, such as ``digital_hold``."""
    row = db.get(model, entity_id)
    if row is None:
        label = entity.replace("_", " ").capitalize()
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": entity, "id": entity_id})
    return row


def get_resource_or_404(db: Session, resource_id: int) -> DigitalResource:
    return get_or_404(db, DigitalResource, resource_id, "digital_resource")


def audit(
    db: Session, now: datetime.datetime, actor_id: int | None, event: str, entity: Entity, **details: Any
) -> None:
    """Record ``event`` on ``entity``, a ``(entity_type, entity_id)`` pair."""
    entity_type, entity_id = entity
    record(
        db, at=now, event=event, actor_user_id=actor_id, entity_type=entity_type, entity_id=entity_id, details=details
    )


# --- conditions ------------------------------------------------------------------------------


def active_loan_clause(now: datetime.datetime) -> sa.ColumnElement[bool]:
    """An ``open`` loan before its ``due_at``."""
    return sa.and_(DigitalLoan.status == LOAN_OPEN, DigitalLoan.due_at > now)


def finished_loan_clause(now: datetime.datetime) -> sa.ColumnElement[bool]:
    """An ``open`` loan whose ``due_at`` has been reached."""
    return sa.and_(DigitalLoan.status == LOAN_OPEN, DigitalLoan.due_at <= now)


def open_session_clause(now: datetime.datetime) -> sa.ColumnElement[bool]:
    """A session that is not closed and has not expired."""
    return sa.and_(DigitalSession.closed_at.is_(None), DigitalSession.expires_at > now)


def kept_hold_clause(now: datetime.datetime) -> sa.ColumnElement[bool]:
    """A ``ready`` hold that has not lapsed: it keeps a copy."""
    return sa.and_(DigitalHold.status == HOLD_READY, DigitalHold.ready_until >= now)


def _live_hold_clause(now: datetime.datetime) -> sa.ColumnElement[bool]:
    """A ``waiting`` hold or a hold that keeps a copy."""
    return sa.or_(DigitalHold.status == HOLD_WAITING, kept_hold_clause(now))


def hold_queue_stmt(*conditions: sa.ColumnElement[bool]) -> sa.Select[tuple[DigitalHold]]:
    """Holds that meet ``conditions``, in queue order (oldest first)."""
    return sa.select(DigitalHold).where(*conditions).order_by(DigitalHold.created_at, DigitalHold.id)


def active_hold_stmt(*conditions: sa.ColumnElement[bool]) -> sa.Select[tuple[DigitalHold]]:
    """``waiting`` and ``ready`` holds (a ``ready`` hold may have lapsed) that meet ``conditions``, in queue order."""
    return hold_queue_stmt(DigitalHold.status.in_(HOLD_ACTIVE_STATUSES), *conditions)


# --- capacity and counts ---------------------------------------------------------------------


def licenses_of(db: Session, resource_id: int) -> list[DigitalLicense]:
    stmt = sa.select(DigitalLicense).where(DigitalLicense.resource_id == resource_id)
    return list(db.scalars(stmt.order_by(DigitalLicense.starts_on, DigitalLicense.id)))


def capacity_on(db: Session, resource_id: int, day: datetime.date) -> int:
    return sum(lic.copies for lic in licenses_of(db, resource_id) if lic.counts_on(day))


def capacity_at(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return capacity_on(db, resource_id, now.date())


def _count(db: Session, stmt: sa.Select[Any]) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(stmt.subquery())) or 0


def active_loan_count(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return _count(db, sa.select(DigitalLoan.id).where(DigitalLoan.resource_id == resource_id, active_loan_clause(now)))


def open_loan_id(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> int | None:
    """The id of an active loan of the member for the resource, if there is one."""
    return db.scalar(
        sa.select(DigitalLoan.id)
        .where(DigitalLoan.member_id == member_id, DigitalLoan.resource_id == resource_id, active_loan_clause(now))
        .limit(1)
    )


def kept_copy_count(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return _count(db, sa.select(DigitalHold.id).where(DigitalHold.resource_id == resource_id, kept_hold_clause(now)))


def waiting_count(db: Session, resource_id: int) -> int:
    return _count(
        db, sa.select(DigitalHold.id).where(DigitalHold.resource_id == resource_id, DigitalHold.status == HOLD_WAITING)
    )


def free_copies(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return max(
        capacity_at(db, resource_id, now)
        - active_loan_count(db, resource_id, now)
        - kept_copy_count(db, resource_id, now)
        - waiting_count(db, resource_id),
        0,
    )


def open_sessions(db: Session, resource_id: int, now: datetime.datetime) -> list[DigitalSession]:
    stmt = sa.select(DigitalSession).where(DigitalSession.resource_id == resource_id, open_session_clause(now))
    return list(db.scalars(stmt.order_by(DigitalSession.expires_at, DigitalSession.id)))


def free_seats(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return max(capacity_at(db, resource_id, now) - len(open_sessions(db, resource_id, now)), 0)


def member_active_loans(db: Session, member_id: int, now: datetime.datetime) -> int:
    return _count(db, sa.select(DigitalLoan.id).where(DigitalLoan.member_id == member_id, active_loan_clause(now)))


def member_open_sessions(db: Session, member_id: int, now: datetime.datetime) -> int:
    return _count(
        db, sa.select(DigitalSession.id).where(DigitalSession.member_id == member_id, open_session_clause(now))
    )


def member_holds(db: Session, member_id: int, now: datetime.datetime) -> int:
    """``waiting`` holds and ``ready`` holds that are not lapsed."""
    return _count(db, sa.select(DigitalHold.id).where(DigitalHold.member_id == member_id, _live_hold_clause(now)))


def member_waiting_count(db: Session, member_id: int) -> int:
    return _count(
        db, sa.select(DigitalHold.id).where(DigitalHold.member_id == member_id, DigitalHold.status == HOLD_WAITING)
    )


def member_ready_count(db: Session, member_id: int, now: datetime.datetime) -> int:
    """The member's ``ready`` holds that are not lapsed."""
    return _count(db, sa.select(DigitalHold.id).where(DigitalHold.member_id == member_id, kept_hold_clause(now)))


def current_hold(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> DigitalHold | None:
    """The member's ``waiting`` hold or not lapsed ``ready`` hold of the resource."""
    stmt = sa.select(DigitalHold).where(
        DigitalHold.member_id == member_id, DigitalHold.resource_id == resource_id, _live_hold_clause(now)
    )
    return db.scalars(stmt.order_by(DigitalHold.id)).first()


def usable_ready_hold(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> DigitalHold | None:
    stmt = sa.select(DigitalHold).where(
        DigitalHold.member_id == member_id, DigitalHold.resource_id == resource_id, kept_hold_clause(now)
    )
    return db.scalars(stmt.order_by(DigitalHold.id)).first()


def hold_position(db: Session, hold: DigitalHold) -> int | None:
    """``position`` of a ``waiting`` hold (25.1)."""
    if hold.status != HOLD_WAITING:
        return None
    earlier = _count(
        db,
        sa.select(DigitalHold.id).where(
            DigitalHold.resource_id == hold.resource_id,
            DigitalHold.status == HOLD_WAITING,
            sa.or_(
                DigitalHold.created_at < hold.created_at,
                sa.and_(DigitalHold.created_at == hold.created_at, DigitalHold.id < hold.id),
            ),
        ),
    )
    return 1 + earlier
