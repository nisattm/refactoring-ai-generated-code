"""Eligibility checks of digital resources: the error factory, the debt of a member and LIB-DIG-16."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.digital.models import DigitalResource
from lms.digital.rules import DEBT_BLOCK
from lms.fines import service as fines
from lms.members.models import Member


def error(code: str, message: str, **details: Any) -> Conflict:
    return Conflict(message, code=code, details=details)


def require_ebook(resource: DigitalResource) -> None:
    """E-book actions (borrow, hold) need an e-book."""
    if resource.kind != "ebook":
        raise error("WRONG_RESOURCE_KIND", "The resource is a database, not an e-book", kind=resource.kind)


def require_database(resource: DigitalResource) -> None:
    """Sessions need a database."""
    if resource.kind != "database":
        raise error("WRONG_RESOURCE_KIND", "The resource is an e-book, not a database", kind=resource.kind)


def total_debt(db: Session, member_id: int, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    """LIB-FEE-09."""
    return fines.outstanding_fees(db, member_id) + fines.accrued_late_fees(db, member_id, now, holidays)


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
        raise error(
            "MEMBER_BLOCKED_BY_DEBT",
            "The member's debt blocks digital resources",
            total_debt=format_amount(debt),
        )
