"""Helpers shared by the routers of the API layer."""

from __future__ import annotations

import datetime
from typing import Annotated, Any

from fastapi import Path, Request, Response
from pydantic import BaseModel

from lms.auth.deps import Principal
from lms.core.clock import local_now, today
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.settings import Settings
from lms.core.text import normalize
from lms.core.timeutil import parse_date

# --- path parameters ---------------------------------------------------------------

PathId = Annotated[int, Path(ge=1)]
"""A positive integer identifier in the URL path."""

# --- settings and clock ------------------------------------------------------------


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


def now_of(request: Request) -> datetime.datetime:
    """The current local date and time according to the configured clock."""
    return local_now(settings_of(request).clock)


def today_of(request: Request) -> datetime.date:
    """The current local date according to the configured clock."""
    return today(settings_of(request).clock)


# --- ownership rules ---------------------------------------------------------------


def ensure_own_or_staff(principal: Principal, member_id: int, message: str) -> None:
    """LIB-AUTH-25: a member may only address their own records; staff may address any."""
    if principal.user.role == "member" and principal.user.member_id != member_id:
        raise Forbidden(message)


def ensure_own_user_or_admin(principal: Principal, user_id: int) -> None:
    """LIB-AUTH-19: a non-admin may only read their own user record.

    Callers run this before the existence check, so a non-admin cannot probe which user ids exist.
    """
    if principal.user.role != "admin" and user_id != principal.user.id:
        raise Forbidden("Only your own user record can be read")


# --- request bodies ----------------------------------------------------------------


def body_fields(body: BaseModel, *, exclude: frozenset[str] = frozenset()) -> dict[str, Any]:
    """The fields of a request body, by name, with their validated Python values.

    Unlike ``model_dump()`` this does not serialize: a ``Money`` field stays a ``Decimal``.
    """
    return {name: getattr(body, name) for name in type(body).model_fields if name not in exclude}


def patch_fields(body: BaseModel) -> dict[str, Any]:
    """The fields the client actually sent in a PATCH body, by name."""
    return {name: getattr(body, name) for name in body.model_fields_set}


# --- text search -------------------------------------------------------------------


def search_needle(q: str | None) -> str:
    """The normalized text to search for (LIB-COM-30); empty when there is nothing to search for."""
    return normalize(q.strip()) if q is not None else ""


# --- date query parameters ---------------------------------------------------------

DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"
REQUIRED_PROBLEM = "field required"


def parse_optional_date(name: str, raw: str | None) -> datetime.date | None:
    """Parse an optional ``YYYY-MM-DD`` query value; an invalid value raises a validation error."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


def collect_required_date(name: str, raw: str | None, problems: list[dict[str, str]]) -> datetime.date | None:
    """Parse a required ``YYYY-MM-DD`` query value; a problem is appended to ``problems`` instead of raised."""
    if raw is None:
        problems.append({"field": name, "problem": REQUIRED_PROBLEM})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": DATE_PROBLEM})
        return None


# --- CSV responses -----------------------------------------------------------------

CSV_TYPE = "text/csv; charset=utf-8"


def csv_response(text: str) -> Response:
    return Response(content=text.encode("utf-8"), media_type=CSV_TYPE)
