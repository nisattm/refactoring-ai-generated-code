"""Helpers shared by the routers of the API layer."""

from __future__ import annotations

import datetime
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

MemberId = PathId
BranchId = PathId
BookId = PathId
CopyId = PathId

DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"
CSV_TYPE = "text/csv; charset=utf-8"


def now_of(request: Request) -> datetime.datetime:
    """The current local date-time of the application's clock."""
    return local_now(request.app.state.settings.clock)


def today_of(request: Request) -> datetime.date:
    """The current local date of the application's clock."""
    return today(request.app.state.settings.clock)


def is_staff(principal: Principal) -> bool:
    return principal.user.role != "member"


def is_member(principal: Principal) -> bool:
    return principal.user.role == "member"


def own_member_id(principal: Principal) -> int:
    """The member id behind a ``member`` user; ``403 FORBIDDEN`` when there is none."""
    member_id = principal.user.member_id
    if member_id is None:
        raise Forbidden("The authenticated user has no member record")
    return member_id


def own_member(db: Session, principal: Principal) -> Member:
    """The member behind a ``member`` user; ``403 FORBIDDEN`` when there is none."""
    member = db.get(Member, principal.user.member_id) if principal.user.member_id is not None else None
    if member is None:
        raise Forbidden("The authenticated user has no member record")
    return member


def require_own_or_staff(principal: Principal, member_id: int, message: str) -> None:
    """LIB-AUTH-25: a member may only address their own data."""
    if is_member(principal) and principal.user.member_id != member_id:
        raise Forbidden(message)


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """Parse an optional ``YYYY-MM-DD`` query value; an invalid one is a validation error."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


def collect_date(
    name: str, raw: str | None, problems: list[dict[str, str]], *, required: bool = False
) -> datetime.date | None:
    """Parse a ``YYYY-MM-DD`` query value, recording a problem instead of raising."""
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
    first: str | None, to: str | None, max_days: int = 365
) -> tuple[datetime.date, datetime.date]:
    """The required ``from``/``to`` query pair of a report, at most 366 days long including both ends."""
    problems: list[dict[str, str]] = []
    start = collect_date("from", first, problems, required=True)
    end = collect_date("to", to, problems, required=True)
    if problems:
        raise ValidationFailed(problems)
    assert start is not None and end is not None
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days > max_days:
        raise ValidationFailed.single("to", "the range must not be longer than 366 days including both ends")
    return start, end


def sent_fields(body: BaseModel) -> dict[str, Any]:
    """The fields a client sent in a PATCH body, with their parsed values."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def reject_nulls(
    fields: dict[str, Any], *, only: tuple[str, ...] | None = None, exclude: tuple[str, ...] = ()
) -> None:
    """Reject PATCH fields that were sent as ``null`` although they are not nullable."""
    candidates = only if only is not None else tuple(fields)
    nulls = [name for name in candidates if name in fields and fields[name] is None and name not in exclude]
    if nulls:
        raise ValidationFailed([{"field": name, "problem": "value must not be null"} for name in nulls])


def fields_of(body: BaseModel) -> dict[str, Any]:
    """The parsed values of a request body (``model_dump`` would serialize amounts to strings)."""
    return {name: getattr(body, name) for name in type(body).model_fields}
