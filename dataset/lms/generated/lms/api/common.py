"""Building blocks shared by the routers: request context, path ids, ownership and query parsing."""

from __future__ import annotations

import datetime
import re
from typing import Annotated, Any

from fastapi import Depends, Path, Request, Response
from pydantic import BaseModel

from lms.auth.deps import Principal
from lms.core.clock import local_now
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.settings import Settings
from lms.core.timeutil import parse_date

CSV_TYPE = "text/csv; charset=utf-8"

DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"
_INT_RE = re.compile(r"^[+-]?\d+$")

# --- request context -------------------------------------------------------------------


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _now(request: Request) -> datetime.datetime:
    return local_now(_settings(request).clock)


def _today(request: Request) -> datetime.date:
    return _now(request).date()


SettingsDep = Annotated[Settings, Depends(_settings)]
NowDep = Annotated[datetime.datetime, Depends(_now)]  # local time of the application clock
TodayDep = Annotated[datetime.date, Depends(_today)]  # LIB-COM-02

# --- path parameters -------------------------------------------------------------------

IdPath = Annotated[int, Path(ge=1)]

# --- request bodies --------------------------------------------------------------------


def patch_fields(body: BaseModel) -> dict[str, Any]:
    """The fields a PATCH body actually contains (explicit ``null`` included)."""
    return {name: getattr(body, name) for name in body.model_fields_set}


# --- ownership -------------------------------------------------------------------------


def ensure_own_or_staff(principal: Principal, member_id: int, what: str) -> None:
    """LIB-AUTH-25: a member may only address their own ``what``."""
    if principal.user.role == "member" and principal.user.member_id != member_id:
        raise Forbidden(f"Only your own {what} can be accessed")


# --- query parameters ------------------------------------------------------------------


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """Parse an optional ``YYYY-MM-DD`` query parameter."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


class QueryParams:
    """Parses required raw query parameters and reports every invalid one together (LIB-CORE-06)."""

    def __init__(self) -> None:
        self.problems: list[dict[str, str]] = []

    def _fail(self, name: str, problem: str) -> None:
        self.problems.append({"field": name, "problem": problem})

    def date(self, name: str, raw: str | None) -> datetime.date | None:
        if raw is None:
            self._fail(name, "field required")
            return None
        try:
            return parse_date(raw.strip())
        except ValueError:
            self._fail(name, DATE_PROBLEM)
            return None

    def integer(self, name: str, raw: str | None, low: int, high: int) -> int | None:
        if raw is None:
            self._fail(name, "field required")
            return None
        text = raw.strip()
        if not _INT_RE.match(text) or not low <= int(text) <= high:
            self._fail(name, f"expected an integer between {low} and {high}")
            return None
        return int(text)

    def check(self) -> None:
        if self.problems:
            raise ValidationFailed(self.problems)


# --- responses -------------------------------------------------------------------------


def csv_response(text: str) -> Response:
    return Response(content=text.encode("utf-8"), media_type=CSV_TYPE)


def no_content() -> Response:
    return Response(status_code=204)
