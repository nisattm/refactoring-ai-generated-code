"""Checks shared by loans, holds and sessions (LIB-DIG-16)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

from sqlalchemy.orm import Session

from lms.core.money import format_amount
from lms.digital import state
from lms.digital.models import DigitalResource
from lms.digital.rules import DEBT_BLOCK
from lms.fines import service as fines
from lms.members.models import Member


def total_debt(db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    """LIB-FEE-09."""
    return fines.outstanding_fees(db, member_id) + fines.accrued_late_fees(db, member_id, now, holidays)


def require_ebook(resource: DigitalResource) -> None:
    if resource.kind != "ebook":
        raise state.error("WRONG_RESOURCE_KIND", "The resource is a database, not an e-book", kind=resource.kind)


def require_database(resource: DigitalResource) -> None:
    if resource.kind != "database":
        raise state.error("WRONG_RESOURCE_KIND", "The resource is an e-book, not a database", kind=resource.kind)


def require_member_and_resource(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], resource: DigitalResource, member: Member
) -> None:
    """LIB-DIG-16 (2) to (6)."""
    if not resource.is_active:
        raise state.error("RESOURCE_INACTIVE", "The digital resource is inactive", resource_id=resource.id)
    if member.status == "passive":
        raise state.error("MEMBER_PASSIVE", "The member is passive")
    if now.date() > member.valid_until:
        raise state.error("MEMBERSHIP_EXPIRED", "The membership has expired")
    if member.membership_type == "guest":
        raise state.error("DIGITAL_NOT_ALLOWED_FOR_TYPE", "Guests cannot use digital resources")
    debt = total_debt(db, member.id, now, holidays)
    if debt >= DEBT_BLOCK:
        raise state.error(
            "MEMBER_BLOCKED_BY_DEBT", "The member's debt blocks digital resources", total_debt=format_amount(debt)
        )


def require_capacity(db: Session, resource: DigitalResource, now: datetime.datetime) -> int:
    """The capacity of the resource now; a resource without an active license cannot be used."""
    capacity = state.capacity_at(db, resource.id, now)
    if capacity == 0:
        raise state.error("NO_ACTIVE_LICENSE", "The resource has no active license")
    return capacity


def require_not_borrowed(db: Session, resource: DigitalResource, member: Member, now: datetime.datetime) -> None:
    loan_id = state.open_loan_id(db, member.id, resource.id, now)
    if loan_id is not None:
        raise state.error("ALREADY_BORROWED", "The member has already borrowed this e-book", loan_id=loan_id)
