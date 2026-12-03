"""Helpers shared by the routers: path ids, clock access, ownership checks and query-date parsing."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, Path, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.auth.deps import Principal, require_roles
from lms.core.clock import local_now, today
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.settings import Settings
from lms.core.timeutil import parse_date
from lms.members.models import Member

# A positive integer path parameter; routers alias it with the name of the addressed resource.
PathId = Annotated[int, Path(ge=1)]

MemberOnly = Annotated[Principal, Depends(require_roles("member"))]

DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"
NO_MEMBER_RECORD = "The authenticated user has no member record"


# --- clock and settings -----------------------------------------------------------------------


def app_settings(request: Request) -> Settings:
    return request.app.state.settings


def request_now(request: Request) -> datetime.datetime:
    """The current local time of the application's clock."""
    return local_now(app_settings(request).clock)


def request_today(request: Request) -> datetime.date:
    """LIB-COM-02: today's local date of the application's clock."""
    return today(app_settings(request).clock)


# --- principals -------------------------------------------------------------------------------


def is_member(principal: Principal) -> bool:
    return principal.user.role == "member"


def is_staff(principal: Principal) -> bool:
    return principal.user.role != "member"


def own_member_id(principal: Principal) -> int:
    """The member id behind a ``member`` user."""
    member_id = principal.user.member_id
    if member_id is None:
        raise Forbidden(NO_MEMBER_RECORD)
    return member_id


def own_member(db: Session, principal: Principal) -> Member:
    """The member record behind a ``member`` user."""
    member_id = principal.user.member_id
    member = db.get(Member, member_id) if member_id is not None else None
    if member is None:
        raise Forbidden(NO_MEMBER_RECORD)
    return member


def own_or_staff_guard(subject: str) -> Callable[[Principal, int], None]:
    """LIB-AUTH-25: build a check that a member may only address their own ``subject``."""

    def check(principal: Principal, member_id: int) -> None:
        if is_member(principal) and principal.user.member_id != member_id:
            raise Forbidden(f"Only your own {subject} can be accessed")

    return check


# --- request bodies ---------------------------------------------------------------------------


def fields_set(body: BaseModel) -> dict[str, Any]:
    """The fields a PATCH body actually sent, with their parsed values."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def reject_nulls(fields: dict[str, Any], names: tuple[str, ...] | None = None) -> None:
    """Fail with 422 when a PATCH sent ``null`` for a field that is not nullable.

    ``names`` restricts the check to those fields (reported in that order); otherwise every sent field is checked.
    """
    candidates = [n for n in names if n in fields] if names is not None else list(fields)
    nulls = [name for name in candidates if fields[name] is None]
    if nulls:
        raise ValidationFailed([{"field": name, "problem": "value must not be null"} for name in nulls])


def fields_of(body: BaseModel) -> dict[str, Any]:
    """The parsed values of a request body (``model_dump`` would serialize amounts to strings)."""
    return {name: getattr(body, name) for name in type(body).model_fields}


# --- query-date parsing -----------------------------------------------------------------------


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """Parse an optional ``YYYY-MM-DD`` query value; an invalid one fails with 422."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


def required_date_range(first: str | None, last: str | None, max_days: int) -> tuple[datetime.date, datetime.date]:
    """Parse the required ``from``/``to`` pair of a report; the range may span at most ``max_days`` + 1 days."""
    problems: list[dict[str, str]] = []
    start = collect_date("from", first, problems)
    end = collect_date("to", last, problems)
    if problems:
        raise ValidationFailed(problems)
    assert start is not None and end is not None
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days > max_days:
        raise ValidationFailed.single("to", "the range must not be longer than 366 days including both ends")
    return start, end


def collect_date(
    name: str, raw: str | None, problems: list[dict[str, str]], *, required: bool = True
) -> datetime.date | None:
    """Parse a ``YYYY-MM-DD`` query value, recording problems so several fields can be reported at once."""
    if raw is None:
        if required:
            problems.append({"field": name, "problem": "field required"})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": DATE_PROBLEM})
        return None
