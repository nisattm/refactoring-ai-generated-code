"""Shared lookups, counts and audit helpers of module 17 (25.1)."""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.digital.models import DigitalHold, DigitalLicense, DigitalLoan, DigitalResource, DigitalSession


def error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def get_or_404[T](db: Session, model: type[T], entity_id: int, label: str) -> T:
    """Load a digital entity; ``label`` is its name without the ``digital_`` prefix (``"loan"``, ``"hold"`` ...)."""
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(
            f"Digital {label} {entity_id} does not exist", details={"resource": f"digital_{label}", "id": entity_id}
        )
    return entity


def get_resource_or_404(db: Session, resource_id: int) -> DigitalResource:
    return get_or_404(db, DigitalResource, resource_id, "resource")


def audit(
    db: Session, now: datetime.datetime, actor_id: int | None, event: str, entity_type: str, entity_id: int | None, **details: Any
) -> None:
    record(
        db, at=now, event=event, actor_user_id=actor_id, entity_type=entity_type, entity_id=entity_id, details=details
    )


# --- queries ---------------------------------------------------------------------------------


def _count(db: Session, model: type[Any], *clauses: sa.ColumnElement[bool]) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(model).where(*clauses)) or 0


def resource_hold_stmt(resource_id: int, status: str) -> sa.Select[tuple[DigitalHold]]:
    """The holds of a resource in ``status``, in queue order (LIB-DIG-24)."""
    return (
        sa.select(DigitalHold)
        .where(DigitalHold.resource_id == resource_id, DigitalHold.status == status)
        .order_by(DigitalHold.created_at, DigitalHold.id)
    )


# --- capacity and counts ---------------------------------------------------------------------


def licenses_of(db: Session, resource_id: int) -> list[DigitalLicense]:
    stmt = sa.select(DigitalLicense).where(DigitalLicense.resource_id == resource_id)
    return list(db.scalars(stmt.order_by(DigitalLicense.starts_on, DigitalLicense.id)))


def capacity_of(licenses: Iterable[DigitalLicense], day: datetime.date) -> int:
    """Copies (or seats) of the licenses that count on ``day``."""
    return sum(lic.copies for lic in licenses if lic.counts_on(day))


def capacity_on(db: Session, resource_id: int, day: datetime.date) -> int:
    return capacity_of(licenses_of(db, resource_id), day)


def capacity_at(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return capacity_on(db, resource_id, now.date())


def active_loan_count(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return _count(db, DigitalLoan, DigitalLoan.resource_id == resource_id, DigitalLoan.active_clause(now))


def kept_copy_count(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return _count(db, DigitalHold, DigitalHold.resource_id == resource_id, DigitalHold.kept_clause(now))


def waiting_count(db: Session, resource_id: int) -> int:
    return _count(db, DigitalHold, DigitalHold.resource_id == resource_id, DigitalHold.status == "waiting")


def free_copies(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return max(
        capacity_at(db, resource_id, now)
        - active_loan_count(db, resource_id, now)
        - kept_copy_count(db, resource_id, now)
        - waiting_count(db, resource_id),
        0,
    )


def open_sessions(db: Session, resource_id: int, now: datetime.datetime) -> list[DigitalSession]:
    stmt = sa.select(DigitalSession).where(DigitalSession.resource_id == resource_id, DigitalSession.open_clause(now))
    return list(db.scalars(stmt.order_by(DigitalSession.expires_at, DigitalSession.id)))


def free_seats(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return max(capacity_at(db, resource_id, now) - len(open_sessions(db, resource_id, now)), 0)


def member_active_loans(db: Session, member_id: int, now: datetime.datetime) -> int:
    return _count(db, DigitalLoan, DigitalLoan.member_id == member_id, DigitalLoan.active_clause(now))


def member_open_sessions(db: Session, member_id: int, now: datetime.datetime) -> int:
    return _count(db, DigitalSession, DigitalSession.member_id == member_id, DigitalSession.open_clause(now))


def member_waiting_holds(db: Session, member_id: int) -> int:
    return _count(db, DigitalHold, DigitalHold.member_id == member_id, DigitalHold.status == "waiting")


def member_ready_holds(db: Session, member_id: int, now: datetime.datetime) -> int:
    """``ready`` holds that are not lapsed."""
    return _count(db, DigitalHold, DigitalHold.member_id == member_id, DigitalHold.kept_clause(now))


def member_holds(db: Session, member_id: int, now: datetime.datetime) -> int:
    """``waiting`` holds and ``ready`` holds that are not lapsed."""
    return _count(db, DigitalHold, DigitalHold.member_id == member_id, DigitalHold.live_clause(now))


def current_hold(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> DigitalHold | None:
    """The member's ``waiting`` hold or not lapsed ``ready`` hold of the resource."""
    stmt = sa.select(DigitalHold).where(
        DigitalHold.member_id == member_id, DigitalHold.resource_id == resource_id, DigitalHold.live_clause(now)
    )
    return db.scalars(stmt.order_by(DigitalHold.id)).first()


def usable_ready_hold(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> DigitalHold | None:
    stmt = sa.select(DigitalHold).where(
        DigitalHold.member_id == member_id, DigitalHold.resource_id == resource_id, DigitalHold.kept_clause(now)
    )
    return db.scalars(stmt.order_by(DigitalHold.id)).first()


def open_loan_id(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> int | None:
    """Id of the member's active loan of the resource, if any."""
    return db.scalar(
        sa.select(DigitalLoan.id)
        .where(DigitalLoan.member_id == member_id, DigitalLoan.resource_id == resource_id, DigitalLoan.active_clause(now))
        .limit(1)
    )


def hold_position(db: Session, hold: DigitalHold) -> int | None:
    """``position`` of a ``waiting`` hold (25.1)."""
    if hold.status != "waiting":
        return None
    earlier = _count(
        db,
        DigitalHold,
        DigitalHold.resource_id == hold.resource_id,
        DigitalHold.status == "waiting",
        sa.or_(
            DigitalHold.created_at < hold.created_at,
            sa.and_(DigitalHold.created_at == hold.created_at, DigitalHold.id < hold.id),
        ),
    )
    return 1 + earlier
