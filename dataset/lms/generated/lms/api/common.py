"""Helpers shared by the routers: request context, path ids, ownership checks and query-parameter parsing."""

from __future__ import annotations

import datetime
import re
from typing import Annotated, Any

from fastapi import Path, Request
from pydantic import BaseModel

from lms.auth.deps import Principal
from lms.core.clock import local_now, today
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.settings import Settings
from lms.core.text import normalize
from lms.core.timeutil import parse_date

PathId = Annotated[int, Path(ge=1)]

CSV_TYPE = "text/csv; charset=utf-8"

DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"
REQUIRED_PROBLEM = "field required"

_INT_RE = re.compile(r"^[+-]?\d+$")


# --- request context ----------------------------------------------------------------


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


def now_of(request: Request) -> datetime.datetime:
    """Current local date-time from the application's clock (LIB-COM-02)."""
    return local_now(settings_of(request).clock)


def today_of(request: Request) -> datetime.date:
    """Current local date from the application's clock (LIB-COM-02)."""
    return today(settings_of(request).clock)


# --- request bodies -----------------------------------------------------------------


def changed_fields(body: BaseModel) -> dict[str, Any]:
    """The fields a PATCH body actually contains, including explicit nulls."""
    return {name: getattr(body, name) for name in body.model_fields_set}


# --- ownership ----------------------------------------------------------------------


def ensure_own_or_staff(principal: Principal, member_id: int, what: str) -> None:
    """LIB-AUTH-25: a member may only address their own ``what``; staff may address any."""
    if principal.user.role == "member" and principal.user.member_id != member_id:
        raise Forbidden(f"Only your own {what} can be accessed")


# --- query parameters ---------------------------------------------------------------


def parse_date_param(name: str, raw: str | None) -> datetime.date | None:
    """An optional date query parameter; an unparsable value is a validation error."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


def search_needle(q: str | None) -> str:
    """The normalized form of a ``q`` filter (LIB-COM-30); empty when no filter applies."""
    return normalize(q.strip()) if q is not None else ""


class QueryParams:
    """Parses required query parameters and reports every invalid one at once (LIB-CORE-06)."""

    def __init__(self) -> None:
        self.problems: list[dict[str, str]] = []

    def _problem(self, name: str, problem: str) -> None:
        self.problems.append({"field": name, "problem": problem})

    def date(self, name: str, raw: str | None) -> datetime.date | None:
        if raw is None:
            self._problem(name, REQUIRED_PROBLEM)
            return None
        try:
            return parse_date(raw.strip())
        except ValueError:
            self._problem(name, DATE_PROBLEM)
            return None

    def integer(self, name: str, raw: str | None, low: int, high: int) -> int | None:
        if raw is None:
            self._problem(name, REQUIRED_PROBLEM)
            return None
        text = raw.strip()
        if not _INT_RE.match(text) or not low <= int(text) <= high:
            self._problem(name, f"expected an integer between {low} and {high}")
            return None
        return int(text)

    def check(self) -> None:
        if self.problems:
            raise ValidationFailed(self.problems)
