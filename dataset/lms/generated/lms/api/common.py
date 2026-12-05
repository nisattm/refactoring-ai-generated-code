"""Helpers shared by the routers: request clock, member checks and query-date parsing."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request

from lms.auth.deps import Principal, require_roles
from lms.core.clock import local_now, today
from lms.core.db import SessionDep
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.timeutil import parse_date
from lms.members.models import Member

MemberOnly = Annotated[Principal, Depends(require_roles("member"))]

MAX_REPORT_SPAN_DAYS = 365

_DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"


def now_of(request: Request) -> datetime.datetime:
    """The current local date-time of the application's clock."""
    return local_now(request.app.state.settings.clock)


def today_of(request: Request) -> datetime.date:
    """The current local date of the application's clock."""
    return today(request.app.state.settings.clock)


def is_member(principal: Principal) -> bool:
    return principal.user.role == "member"


def is_staff(principal: Principal) -> bool:
    return principal.user.role != "member"


def own_or_staff_guard(message: str) -> Callable[[Principal, int], None]:
    """LIB-AUTH-25: build a check that lets a member address only their own data (``403`` with ``message``)."""

    def check(principal: Principal, member_id: int) -> None:
        if is_member(principal) and principal.user.member_id != member_id:
            raise Forbidden(message)

    return check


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


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """An optional ``YYYY-MM-DD`` query parameter; an unparsable value is a ``422``."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, _DATE_PROBLEM) from None


def query_date(
    name: str, raw: str | None, problems: list[dict[str, str]], *, required: bool = True
) -> datetime.date | None:
    """A ``YYYY-MM-DD`` query parameter; problems are collected so that several can be reported at once."""
    if raw is None:
        if required:
            problems.append({"field": name, "problem": "field required"})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": _DATE_PROBLEM})
        return None


def required_range(first: str | None, to: str | None) -> tuple[datetime.date, datetime.date]:
    """The required query parameters ``from`` and ``to``; all problems are reported together."""
    problems: list[dict[str, str]] = []
    start = query_date("from", first, problems)
    end = query_date("to", to, problems)
    if problems:
        raise ValidationFailed(problems)
    assert start is not None and end is not None
    return start, end


def check_order(start: datetime.date, end: datetime.date) -> None:
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")


def report_range(first: str | None, to: str | None) -> tuple[datetime.date, datetime.date]:
    """The date range of a report: ``from`` and ``to`` are required, ordered and at most 366 days apart."""
    start, end = required_range(first, to)
    check_order(start, end)
    if (end - start).days > MAX_REPORT_SPAN_DAYS:
        raise ValidationFailed.single("to", "the range must not be longer than 366 days including both ends")
    return start, end
