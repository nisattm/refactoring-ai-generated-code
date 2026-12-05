"""Validation rules of module 3: type-specific fields and uniqueness (LIB-MEM-02, LIB-MEM-05)."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.errors import Conflict
from lms.core.text import normalize
from lms.members.models import Member


def university_id_key(university_id: str | None) -> str | None:
    """The uniqueness key of a university id (LIB-COM-30); ``None`` for guests."""
    return normalize(university_id) if university_id is not None else None


def type_field_problems(membership_type: str, phone: str | None, university_id: str | None) -> list[dict[str, str]]:
    """LIB-MEM-02: the fields that break the type-specific rules."""
    problems: list[dict[str, str]] = []
    if membership_type == "guest":
        if phone is None:
            problems.append({"field": "phone", "problem": "phone is required for guests"})
        if university_id is not None:
            problems.append({"field": "university_id", "problem": "university_id must be null for guests"})
    elif university_id is None:
        problems.append({"field": "university_id", "problem": "university_id is required for this membership type"})
    return problems


def check_unique_email(db: Session, email: str, *, own_user_id: int | None = None) -> None:
    stmt = sa.select(User.id).where(User.email_key == normalize(email))
    if own_user_id is not None:
        stmt = stmt.where(User.id != own_user_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A user with this e-mail address already exists", details={"field": "email"})


def check_unique_university_id(db: Session, university_id: str | None, *, own_member_id: int | None = None) -> None:
    if university_id is None:
        return
    stmt = sa.select(Member.id).where(Member.university_id_key == university_id_key(university_id))
    if own_member_id is not None:
        stmt = stmt.where(Member.id != own_member_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A member with this university_id already exists", details={"field": "university_id"})
