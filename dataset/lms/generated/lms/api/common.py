"""Helpers shared by the routers of the API layer.

Collects the small rules that every router needs: clock and settings access, path-id aliases,
ownership checks, the "only fields the client sent" rule for PATCH bodies, date query parsing and
the CSV response.
"""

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

# --- path ids -----------------------------------------------------------------------------------

PathId = Annotated[int, Path(ge=1)]
"""A positive integer identifier taken from the URL path."""

# One alias per entity keeps the endpoint signatures readable; all share the same constraint.
AuthorId = PathId
BookId = PathId
BranchId = PathId
CopyId = PathId
FeeId = PathId
LoanId = PathId
MemberId = PathId
NotificationId = PathId
OrderId = PathId
PublisherId = PathId
ReservationId = PathId
SupplierId = PathId
TransferId = PathId
UserId = PathId

# --- clock and settings -------------------------------------------------------------------------


def settings_of(request: Request) -> Settings:
    """The application settings the app was created with."""
    return request.app.state.settings


def now_of(request: Request) -> datetime.datetime:
    """The current local time according to the configured clock."""
    return local_now(settings_of(request).clock)


def today_of(request: Request) -> datetime.date:
    """The current local date according to the configured clock."""
    return today(settings_of(request).clock)


# --- authorization ------------------------------------------------------------------------------


def ensure_own_or_staff(principal: Principal, member_id: int, message: str) -> None:
    """LIB-AUTH-25: a member may only address their own records; staff may address any."""
    if principal.user.role == "member" and principal.user.member_id != member_id:
        raise Forbidden(message)


def ensure_own_user_or_admin(principal: Principal, user_id: int) -> None:
    """LIB-AUTH-19: a non-admin may only read their own user record.

    Callers must run this before looking the user up, so that a non-admin cannot tell whether
    another user exists.
    """
    if principal.user.role != "admin" and user_id != principal.user.id:
        raise Forbidden("Only your own user record can be read")


# --- request parsing ----------------------------------------------------------------------------

_DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"


def patch_fields(body: BaseModel) -> dict[str, Any]:
    """The fields the client actually sent in a PATCH body (absent fields stay untouched)."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def search_needle(q: str | None) -> str:
    """The normalized text to search for (LIB-COM-30), or "" when there is nothing to search for."""
    return normalize(q.strip()) if q is not None else ""


def parse_date_query(
    name: str, raw: str | None, problems: list[dict[str, str]] | None = None
) -> datetime.date | None:
    """Parse a ``YYYY-MM-DD`` query value for the field ``name``.

    Without ``problems`` the value is optional: ``None`` yields ``None`` and a malformed value raises
    ``ValidationFailed``. With ``problems`` the value is required and every problem is appended to the
    list (returning ``None``), so that the caller can report all invalid fields at once.
    """
    if raw is None:
        if problems is not None:
            problems.append({"field": name, "problem": "field required"})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        if problems is None:
            raise ValidationFailed.single(name, _DATE_PROBLEM) from None
        problems.append({"field": name, "problem": _DATE_PROBLEM})
        return None


# --- responses ----------------------------------------------------------------------------------

CSV_TYPE = "text/csv; charset=utf-8"


def csv_response(text: str) -> Response:
    """A UTF-8 CSV response carrying ``text``."""
    return Response(content=text.encode("utf-8"), media_type=CSV_TYPE)
