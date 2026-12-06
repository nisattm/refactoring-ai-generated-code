"""Helpers shared by the routers of the API layer."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, Request
from pydantic import BaseModel

from lms.auth.deps import Principal, require_roles
from lms.core.clock import local_now
from lms.core.db import SessionDep
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.timeutil import parse_date
from lms.members.models import Member

MAX_RANGE_DAYS = 365

MemberOnly = Annotated[Principal, Depends(require_roles("member"))]


def is_member(principal: Principal) -> bool:
    return principal.user.role == "member"


def is_staff(principal: Principal) -> bool:
    return principal.user.role != "member"


def own_member_id(principal: Principal) -> int:
    """The id of the member behind a ``member`` user."""
    member_id = principal.user.member_id
    if member_id is None:
        raise Forbidden("The authenticated user has no member record")
    return member_id


def own_member(db: SessionDep, principal: Principal) -> Member:
    """The member behind a ``member`` user."""
    member = db.get(Member, principal.user.member_id) if principal.user.member_id is not None else None
    if member is None:
        raise Forbidden("The authenticated user has no member record")
    return member


def now_of(request: Request) -> datetime.datetime:
    """The current local time of the application clock."""
    return local_now(request.app.state.settings.clock)


def patch_fields(body: BaseModel) -> dict[str, Any]:
    """The fields a PATCH body sets explicitly (an explicit null is kept)."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def declared_fields(body: BaseModel) -> dict[str, Any]:
    """The parsed values of a request body (``model_dump`` would serialize amounts to strings)."""
    return {name: getattr(body, name) for name in type(body).model_fields}


def own_or_staff_guard(message: str) -> Callable[[Principal, int], None]:
    """LIB-AUTH-25: a check that lets a member address only their own data (``403`` with ``message``)."""

    def check(principal: Principal, member_id: int) -> None:
        if principal.user.role == "member" and principal.user.member_id != member_id:
            raise Forbidden(message)

    return check


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """Parse an optional date query parameter; an invalid value is a ``422`` on ``name``."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, "expected a valid date in the form YYYY-MM-DD") from None


def required_date(name: str, raw: str | None, problems: list[dict[str, str]]) -> datetime.date | None:
    """Parse a required date query parameter; a problem is appended instead of raising."""
    if raw is None:
        problems.append({"field": name, "problem": "field required"})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": "expected a valid date in the form YYYY-MM-DD"})
        return None


def required_range(
    first: str | None, to: str | None, max_days: int = MAX_RANGE_DAYS
) -> tuple[datetime.date, datetime.date]:
    """Validate the required ``from``/``to`` pair of a report (both ends included)."""
    problems: list[dict[str, str]] = []
    start = required_date("from", first, problems)
    end = required_date("to", to, problems)
    if problems:
        raise ValidationFailed(problems)
    assert start is not None and end is not None
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days > max_days:
        raise ValidationFailed.single("to", "the range must not be longer than 366 days including both ends")
    return start, end
