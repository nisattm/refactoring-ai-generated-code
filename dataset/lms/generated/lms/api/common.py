"""Helpers shared by the routers: path ids, clock access, ownership checks and query parsing."""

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
from lms.core.timeutil import parse_date
from lms.members.models import Member

# --- path parameters ---------------------------------------------------------------------------

PathId = Annotated[int, Path(ge=1)]
MemberId = PathId
BranchId = PathId
BookId = PathId
CopyId = PathId
LoanId = PathId

MemberOnly = Annotated[Principal, Depends(require_roles("member"))]

DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"
REQUIRED_PROBLEM = "field required"
MAX_REPORT_SPAN_DAYS = 365
CSV_TYPE = "text/csv; charset=utf-8"

# --- clock -------------------------------------------------------------------------------------


def now_of(request: Request) -> datetime.datetime:
    """Current local time of the application's clock."""
    return local_now(request.app.state.settings.clock)


def today_of(request: Request) -> datetime.date:
    """LIB-COM-02: the local date of the application's clock."""
    return today(request.app.state.settings.clock)


# --- principals --------------------------------------------------------------------------------


def is_member(principal: Principal) -> bool:
    return principal.user.role == "member"


def is_staff(principal: Principal) -> bool:
    return principal.user.role != "member"


def own_member(db: Session, principal: Principal) -> Member:
    """The member record behind a ``member`` user; users without one are forbidden."""
    member_id = principal.user.member_id
    member = db.get(Member, member_id) if member_id is not None else None
    if member is None:
        raise Forbidden("The authenticated user has no member record")
    return member


def acting_member_id(
    principal: Principal,
    body_member_id: int | None,
    *,
    sent_by_member: str,
    missing_for_staff: str,
    no_member_record: str = "The authenticated user has no member record",
) -> int:
    """The member a request acts for: staff must send ``member_id`` in the body, a member must not."""
    if is_member(principal):
        if body_member_id is not None:
            raise ValidationFailed.single("member_id", sent_by_member)
        member_id = principal.user.member_id
        if member_id is None:
            raise Forbidden(no_member_record)
        return member_id
    if body_member_id is None:
        raise ValidationFailed.single("member_id", missing_for_staff)
    return body_member_id


def own_or_staff_guard(message: str) -> Callable[[Principal, int], None]:
    """LIB-AUTH-25: build a check that lets a member address only their own data (staff may address any)."""

    def check(principal: Principal, member_id: int) -> None:
        if is_member(principal) and principal.user.member_id != member_id:
            raise Forbidden(message)

    return check


# --- request bodies ----------------------------------------------------------------------------


def changed_fields(body: BaseModel) -> dict[str, Any]:
    """The fields a PATCH body actually sent (parsed values, not serialized ones)."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def all_fields(body: BaseModel) -> dict[str, Any]:
    """All fields of a request body (``model_dump`` would serialize amounts to strings)."""
    return {name: getattr(body, name) for name in type(body).model_fields}


def reject_nulls(
    fields: dict[str, Any], names: tuple[str, ...] | None = None, *, nullable: tuple[str, ...] = ()
) -> None:
    """PATCH bodies may omit a field but must not set it to null.

    ``names`` limits the fields checked; ``nullable`` lists fields that may be null.
    """
    checked = fields if names is None else {name: fields[name] for name in names if name in fields}
    nulls = [name for name, value in checked.items() if value is None and name not in nullable]
    if nulls:
        raise ValidationFailed([{"field": name, "problem": "value must not be null"} for name in nulls])


# --- query parameters --------------------------------------------------------------------------


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """Parse an optional ``YYYY-MM-DD`` query parameter; an unparsable value is a validation error."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


def collect_date(
    name: str, raw: str | None, problems: list[dict[str, str]], *, required: bool = True
) -> datetime.date | None:
    """Parse a date query parameter, appending to ``problems`` instead of raising (reports all invalid fields)."""
    if raw is None:
        if required:
            problems.append({"field": name, "problem": REQUIRED_PROBLEM})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": DATE_PROBLEM})
        return None


def report_range(first: str | None, to: str | None) -> tuple[datetime.date, datetime.date]:
    """The required ``from``/``to`` pair of a report: both dates valid, ordered and at most 366 days wide."""
    problems: list[dict[str, str]] = []
    start = collect_date("from", first, problems)
    end = collect_date("to", to, problems)
    if problems:
        raise ValidationFailed(problems)
    assert start is not None and end is not None
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days > MAX_REPORT_SPAN_DAYS:
        raise ValidationFailed.single("to", "the range must not be longer than 366 days including both ends")
    return start, end
