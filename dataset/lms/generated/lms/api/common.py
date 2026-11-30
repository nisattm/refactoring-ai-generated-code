"""Helpers shared by the API routers."""

from __future__ import annotations

import datetime
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import Path, Request

from lms.auth.deps import Principal
from lms.core.clock import local_now, today
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.settings import Settings
from lms.core.timeutil import parse_date

CSV_TYPE = "text/csv; charset=utf-8"
DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"

# Path parameters: positive integer identifiers.
PositiveId = Annotated[int, Path(ge=1)]


# --- settings and clock -----------------------------------------------------------


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


def now_of(request: Request) -> datetime.datetime:
    """Current local date-time of the application's clock."""
    return local_now(settings_of(request).clock)


def today_of(request: Request) -> datetime.date:
    """LIB-COM-02: today's local date."""
    return today(settings_of(request).clock)


# --- request data -----------------------------------------------------------------


def patch_fields(body: Any) -> dict[str, Any]:
    """The fields explicitly sent in a PATCH body."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def strip_or_none(value: str | None) -> str | None:
    return value.strip() if value is not None else None


def parse_date_param(name: str, raw: str) -> datetime.date:
    """Parse a date given as text; raises a single-field validation error."""
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


def optional_date_param(name: str, raw: str | None) -> datetime.date | None:
    return parse_date_param(name, raw) if raw is not None else None


def collect_date_param(name: str, raw: str | None, problems: list[dict[str, str]]) -> datetime.date | None:
    """Parse a required date; a problem is appended instead of raising so all can be reported."""
    if raw is None:
        problems.append({"field": name, "problem": "field required"})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": DATE_PROBLEM})
        return None


def where_equal(stmt: sa.Select, *filters: tuple[Any, Any]) -> sa.Select:
    """Add ``column == value`` conditions for every filter whose value is given."""
    for column, value in filters:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


# --- ownership --------------------------------------------------------------------


def ensure_own_or_staff(principal: Principal, member_id: int | None, message: str) -> None:
    """LIB-AUTH-25: a member may only address their own data."""
    if principal.user.role == "member" and principal.user.member_id != member_id:
        raise Forbidden(message)
