"""Helpers shared by the routers: clock access, own-data checks and query-date parsing."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

from fastapi import Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.auth.deps import Principal
from lms.core.clock import local_now
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.timeutil import parse_date
from lms.members.models import Member

DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"


def now_of(request: Request) -> datetime.datetime:
    """The current local date-time of the application's clock."""
    return local_now(request.app.state.settings.clock)


def is_member(principal: Principal) -> bool:
    return principal.user.role == "member"


def is_staff(principal: Principal) -> bool:
    return principal.user.role != "member"


def own_or_staff_guard(message: str) -> Callable[[Principal, int], None]:
    """LIB-AUTH-25: build a check that lets a member address only their own data."""

    def check(principal: Principal, member_id: int) -> None:
        if is_member(principal) and principal.user.member_id != member_id:
            raise Forbidden(message)

    return check


def own_member_id(principal: Principal) -> int:
    """The member id behind a ``member`` user."""
    member_id = principal.user.member_id
    if member_id is None:
        raise Forbidden("The authenticated user has no member record")
    return member_id


def own_member(db: Session, principal: Principal) -> Member:
    """The member record behind a ``member`` user."""
    member = db.get(Member, principal.user.member_id) if principal.user.member_id is not None else None
    if member is None:
        raise Forbidden("The authenticated user has no member record")
    return member


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """Parse an optional ``YYYY-MM-DD`` query parameter (422 when malformed)."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


def date_param(
    name: str, raw: str | None, problems: list[dict[str, str]], *, required: bool = False
) -> datetime.date | None:
    """Parse a ``YYYY-MM-DD`` query parameter, collecting problems instead of raising."""
    if raw is None:
        if required:
            problems.append({"field": name, "problem": "field required"})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": DATE_PROBLEM})
        return None


def required_date(name: str, raw: str | None, problems: list[dict[str, str]]) -> datetime.date | None:
    """Parse a required ``YYYY-MM-DD`` query parameter, collecting problems instead of raising."""
    return date_param(name, raw, problems, required=True)


def required_date_range(
    first: str | None, to: str | None, *, max_days: int, too_long: str
) -> tuple[datetime.date, datetime.date]:
    """The required ``from``/``to`` query parameters, validated as a range of at most ``max_days`` days."""
    problems: list[dict[str, str]] = []
    start = required_date("from", first, problems)
    end = required_date("to", to, problems)
    if problems:
        raise ValidationFailed(problems)
    assert start is not None and end is not None
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days + 1 > max_days:
        raise ValidationFailed.single("to", too_long)
    return start, end


def report_date_range(first: str | None, to: str | None) -> tuple[datetime.date, datetime.date]:
    """The ``from``/``to`` range of a report: at most 366 days including both ends."""
    return required_date_range(
        first, to, max_days=366, too_long="the range must not be longer than 366 days including both ends"
    )


def fields_of(body: BaseModel) -> dict[str, Any]:
    """The parsed values of a request body (``model_dump`` would serialize amounts to strings)."""
    return {name: getattr(body, name) for name in type(body).model_fields}
