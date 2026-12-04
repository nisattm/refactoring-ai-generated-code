"""Membership types (section 7.1) and the rules that depend only on the type."""

from __future__ import annotations

import dataclasses
import datetime
from decimal import Decimal
from typing import Literal

# The four membership type names; the keys of ``MEMBERSHIP_TYPES`` are the same.
MembershipTypeName = Literal["student", "academic", "staff", "guest"]

GUEST = "guest"


@dataclasses.dataclass(frozen=True)
class MembershipType:
    name: MembershipTypeName
    validity_days: int
    loan_period_days: int
    loan_limit: int
    max_renewals: int
    daily_fee: Decimal


MEMBERSHIP_TYPES: dict[str, MembershipType] = {
    t.name: t
    for t in (
        MembershipType("student", 365, 14, 5, 1, Decimal("2.00")),
        MembershipType("academic", 365, 30, 10, 2, Decimal("1.00")),
        MembershipType("staff", 365, 21, 7, 2, Decimal("1.00")),
        MembershipType(GUEST, 90, 7, 2, 0, Decimal("5.00")),
    )
}


def initial_valid_until(membership_type: str, start: datetime.date) -> datetime.date:
    """LIB-MEM-03: the membership covers the validity period including the first day."""
    return start + datetime.timedelta(days=MEMBERSHIP_TYPES[membership_type].validity_days - 1)


def type_field_problems(membership_type: str, phone: str | None, university_id: str | None) -> list[dict[str, str]]:
    """LIB-MEM-02: the fields that break the type-specific rules.

    This is a rule about request data. It only reports the problems; the caller decides
    how to fail. Registration (``register_member``) turns them into ``422 VALIDATION_ERROR``,
    an update (``update_member``) into ``409 MEMBER_FIELDS_INVALID``, because there the rule
    applies to the resulting data compared with the stored member (LIB-COM-28).
    """
    problems: list[dict[str, str]] = []
    if membership_type == GUEST:
        if phone is None:
            problems.append({"field": "phone", "problem": "phone is required for guests"})
        if university_id is not None:
            problems.append({"field": "university_id", "problem": "university_id must be null for guests"})
    elif university_id is None:
        problems.append({"field": "university_id", "problem": "university_id is required for this membership type"})
    return problems
