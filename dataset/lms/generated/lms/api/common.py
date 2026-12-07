"""Helpers shared by the routers of the API layer."""

from __future__ import annotations

import datetime
from collections.abc import Collection
from typing import Annotated, Any

from fastapi import Depends, Path, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.auth.deps import Principal, require_roles
from lms.core.clock import local_now, today
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.timeutil import parse_date
from lms.members.models import Member

PathId = Annotated[int, Path(ge=1)]
MemberOnly = Annotated[Principal, Depends(require_roles("member"))]

NO_MEMBER_RECORD = "The authenticated user has no member record"
DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"
REPORT_MAX_DAYS = 365


# --- clock ---------------------------------------------------------------------------------------


def now_of(request: Request) -> datetime.datetime:
    """The current local date-time of the application's clock."""
    return local_now(request.app.state.settings.clock)


def today_of(request: Request) -> datetime.date:
    """The current local date of the application's clock."""
    return today(request.app.state.settings.clock)


def holidays_of(request: Request) -> frozenset[datetime.date]:
    """The public holidays configured for the application."""
    return request.app.state.settings.holidays


# --- request bodies ------------------------------------------------------------------------------


def parsed_fields(body: BaseModel) -> dict[str, Any]:
    """The parsed values of a request body (``model_dump`` would serialize amounts to strings)."""
    return {name: getattr(body, name) for name in type(body).model_fields}


def provided_fields(body: BaseModel) -> dict[str, Any]:
    """The fields a PATCH body actually carries."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def reject_null_fields(fields: dict[str, Any], *, allowed: Collection[str] = ()) -> None:
    """``422`` for every provided field that is ``null`` although it may not be."""
    nulls = [name for name, value in fields.items() if value is None and name not in allowed]
    if nulls:
        raise ValidationFailed([{"field": name, "problem": "value must not be null"} for name in nulls])


# --- who is asking -------------------------------------------------------------------------------


def is_member(principal: Principal) -> bool:
    return principal.user.role == "member"


def is_staff(principal: Principal) -> bool:
    return principal.user.role != "member"


def ensure_own_or_staff(principal: Principal, member_id: int, message: str) -> None:
    """LIB-AUTH-25: a member may only address their own records."""
    if is_member(principal) and principal.user.member_id != member_id:
        raise Forbidden(message)


def own_member_id(principal: Principal) -> int:
    """The id of the member record behind a ``member`` user."""
    member_id = principal.user.member_id
    if member_id is None:
        raise Forbidden(NO_MEMBER_RECORD)
    return member_id


def own_member(db: Session, principal: Principal) -> Member:
    """The member record behind a ``member`` user."""
    member = db.get(Member, own_member_id(principal))
    if member is None:
        raise Forbidden(NO_MEMBER_RECORD)
    return member


def acting_member_id(principal: Principal, body_member_id: int | None, self_message: str) -> int:
    """The member an action is for: members act for themselves, staff must name the member."""
    if is_member(principal):
        if body_member_id is not None:
            raise ValidationFailed.single("member_id", self_message)
        return own_member_id(principal)
    if body_member_id is None:
        raise ValidationFailed.single("member_id", "member_id is required for librarians and admins")
    return body_member_id


# --- dates in query parameters -------------------------------------------------------------------


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """A date query parameter that may be absent; an invalid one is a ``422``."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


def date_param(
    name: str, raw: str | None, problems: list[dict[str, str]], *, required: bool = True
) -> datetime.date | None:
    """Parse a date query parameter and collect its problem, so that every invalid parameter is reported."""
    if raw is None:
        if required:
            problems.append({"field": name, "problem": "field required"})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": DATE_PROBLEM})
        return None


def required_date_range(
    first: str | None, last: str | None, max_days: int = REPORT_MAX_DAYS
) -> tuple[datetime.date, datetime.date]:
    """The required ``from`` and ``to`` query parameters of a report, as an ordered, bounded range."""
    problems: list[dict[str, str]] = []
    start = date_param("from", first, problems)
    end = date_param("to", last, problems)
    if problems:
        raise ValidationFailed(problems)
    assert start is not None and end is not None
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days > max_days:
        raise ValidationFailed.single("to", "the range must not be longer than 366 days including both ends")
    return start, end
