"""Shared lookups, counts and checks of module 17 (25.1, LIB-DIG-16)."""

from __future__ import annotations

import datetime
from collections.abc import Container, Iterable
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.core.money import format_amount
from lms.digital.models import DigitalHold, DigitalLicense, DigitalLoan, DigitalResource, DigitalSession
from lms.digital.rules import DEBT_BLOCK
from lms.fines import service as fines
from lms.members.models import Member

# --- errors, lookups and audit ---------------------------------------------------------------


def error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def field_problem(field: str, text: str) -> dict[str, str]:
    """One entry of the ``fields`` list of a ``ValidationFailed``."""
    return {"field": field, "problem": text}


def get_or_404(db: Session, model: type[Any], entity_id: int, noun: str) -> Any:
    """The digital entity ``model`` with ``entity_id``; ``noun`` is e.g. ``"loan"``."""
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(
            f"Digital {noun} {entity_id} does not exist", details={"resource": f"digital_{noun}", "id": entity_id}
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


# --- row filters (25.1) ----------------------------------------------------------------------


def open_loan_filter(now: datetime.datetime) -> sa.ColumnElement[bool]:
    """An ``open`` loan before its ``due_at``."""
    return sa.and_(DigitalLoan.status == "open", DigitalLoan.due_at > now)


def open_session_filter(now: datetime.datetime) -> sa.ColumnElement[bool]:
    """A session that is not closed and has not expired."""
    return sa.and_(DigitalSession.closed_at.is_(None), DigitalSession.expires_at > now)


def kept_hold_filter(now: datetime.datetime) -> sa.ColumnElement[bool]:
    """A ``ready`` hold that is not lapsed."""
    return sa.and_(DigitalHold.status == "ready", DigitalHold.ready_until >= now)


def live_hold_filter(now: datetime.datetime) -> sa.ColumnElement[bool]:
    """A ``waiting`` hold or a ``ready`` hold that is not lapsed."""
    return sa.or_(DigitalHold.status == "waiting", kept_hold_filter(now))


# --- capacity and counts ---------------------------------------------------------------------


def licenses_of(db: Session, resource_id: int) -> list[DigitalLicense]:
    stmt = sa.select(DigitalLicense).where(DigitalLicense.resource_id == resource_id)
    return list(db.scalars(stmt.order_by(DigitalLicense.starts_on, DigitalLicense.id)))


def capacity_of(licenses: Iterable[DigitalLicense], day: datetime.date) -> int:
    """Total copies (or seats) of the ``licenses`` that count on ``day``."""
    return sum(lic.copies for lic in licenses if lic.counts_on(day))


def capacity_on(db: Session, resource_id: int, day: datetime.date) -> int:
    return capacity_of(licenses_of(db, resource_id), day)


def capacity_at(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return capacity_on(db, resource_id, now.date())


def _count(db: Session, model: type[Any], *criteria: sa.ColumnElement[bool]) -> int:
    return db.scalar(sa.select(sa.func.count()).select_from(model).where(*criteria)) or 0


def active_loan_count(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return _count(db, DigitalLoan, DigitalLoan.resource_id == resource_id, open_loan_filter(now))


def kept_copy_count(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return _count(db, DigitalHold, DigitalHold.resource_id == resource_id, kept_hold_filter(now))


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
    stmt = sa.select(DigitalSession).where(DigitalSession.resource_id == resource_id, open_session_filter(now))
    return list(db.scalars(stmt.order_by(DigitalSession.expires_at, DigitalSession.id)))


def free_seats(db: Session, resource_id: int, now: datetime.datetime) -> int:
    return max(capacity_at(db, resource_id, now) - len(open_sessions(db, resource_id, now)), 0)


def member_active_loans(db: Session, member_id: int, now: datetime.datetime) -> int:
    return _count(db, DigitalLoan, DigitalLoan.member_id == member_id, open_loan_filter(now))


def member_open_sessions(db: Session, member_id: int, now: datetime.datetime) -> int:
    return _count(db, DigitalSession, DigitalSession.member_id == member_id, open_session_filter(now))


def member_holds(db: Session, member_id: int, now: datetime.datetime) -> int:
    """``waiting`` holds and ``ready`` holds that are not lapsed."""
    return _count(db, DigitalHold, DigitalHold.member_id == member_id, live_hold_filter(now))


def member_waiting_holds(db: Session, member_id: int) -> int:
    return _count(db, DigitalHold, DigitalHold.member_id == member_id, DigitalHold.status == "waiting")


def member_ready_holds(db: Session, member_id: int, now: datetime.datetime) -> int:
    return _count(db, DigitalHold, DigitalHold.member_id == member_id, kept_hold_filter(now))


def open_loan_id(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> int | None:
    """The id of the member's active loan of the resource, if any."""
    return db.scalar(
        sa.select(DigitalLoan.id)
        .where(DigitalLoan.member_id == member_id, DigitalLoan.resource_id == resource_id, open_loan_filter(now))
        .limit(1)
    )


def current_hold(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> DigitalHold | None:
    """The member's ``waiting`` hold or not lapsed ``ready`` hold of the resource."""
    stmt = sa.select(DigitalHold).where(
        DigitalHold.member_id == member_id, DigitalHold.resource_id == resource_id, live_hold_filter(now)
    )
    return db.scalars(stmt.order_by(DigitalHold.id)).first()


def usable_ready_hold(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> DigitalHold | None:
    stmt = sa.select(DigitalHold).where(
        DigitalHold.member_id == member_id, DigitalHold.resource_id == resource_id, kept_hold_filter(now)
    )
    return db.scalars(stmt.order_by(DigitalHold.id)).first()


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


def total_debt(db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    """LIB-FEE-09."""
    return fines.outstanding_fees(db, member_id) + fines.accrued_late_fees(db, member_id, now, holidays)


# --- checks ----------------------------------------------------------------------------------

_KIND_LABELS = {"ebook": "an e-book", "database": "a database"}


def require_kind(resource: DigitalResource, kind: str) -> None:
    """The resource must be an ``ebook`` (loans, holds) or a ``database`` (sessions)."""
    if resource.kind == kind:
        return
    raise error(
        "WRONG_RESOURCE_KIND",
        f"The resource is {_KIND_LABELS[resource.kind]}, not {_KIND_LABELS[kind]}",
        kind=resource.kind,
    )


def require_capacity(db: Session, resource_id: int, now: datetime.datetime) -> int:
    """The capacity of the resource now; at least one license must count."""
    capacity = capacity_at(db, resource_id, now)
    if capacity == 0:
        raise error("NO_ACTIVE_LICENSE", "The resource has no active license")
    return capacity


def require_not_borrowed(db: Session, member_id: int, resource_id: int, now: datetime.datetime) -> None:
    loan_id = open_loan_id(db, member_id, resource_id, now)
    if loan_id is not None:
        raise error("ALREADY_BORROWED", "The member has already borrowed this e-book", loan_id=loan_id)


def require_open_loan(loan: DigitalLoan, now: datetime.datetime) -> None:
    if not loan.is_active(now):
        raise error("LOAN_NOT_OPEN", "The digital loan is not open", status=loan.effective_status(now))


def check_member_and_resource(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], resource: DigitalResource, member: Member
) -> None:
    """LIB-DIG-16 (2) to (6)."""
    if not resource.is_active:
        raise error("RESOURCE_INACTIVE", "The digital resource is inactive", resource_id=resource.id)
    if member.status == "passive":
        raise error("MEMBER_PASSIVE", "The member is passive")
    if now.date() > member.valid_until:
        raise error("MEMBERSHIP_EXPIRED", "The membership has expired")
    if member.membership_type == "guest":
        raise error("DIGITAL_NOT_ALLOWED_FOR_TYPE", "Guests cannot use digital resources")
    debt = total_debt(db, member.id, now, holidays)
    if debt >= DEBT_BLOCK:
        raise error("MEMBER_BLOCKED_BY_DEBT", "The member's debt blocks digital resources", total_debt=format_amount(debt))
