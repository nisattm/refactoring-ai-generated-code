"""Helpers shared by several routers."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Annotated, Any, TypeVar

import sqlalchemy as sa
from fastapi import Path, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.auth.deps import Principal
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.pagination import Page, PageDep, paginate_sequence
from lms.core.text import normalize
from lms.core.timeutil import parse_date

T = TypeVar("T")
R = TypeVar("R")

PositiveId = Annotated[int, Path(ge=1)]

MEMBER_ROLE = "member"

CSV_TYPE = "text/csv; charset=utf-8"

REQUIRED_PROBLEM = "field required"
DATE_FORMAT_PROBLEM = "expected a valid date in the form YYYY-MM-DD"


def own_or_staff(principal: Principal, member_id: int, message: str) -> None:
    """LIB-AUTH-25: a member may only address their own records; `message` is the Forbidden text."""
    if principal.user.role == MEMBER_ROLE and principal.user.member_id != member_id:
        raise Forbidden(message)


def provided_fields(body: BaseModel) -> dict[str, Any]:
    """The fields a PATCH body actually sent, by name."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def _parse_date_or_none(raw: str) -> datetime.date | None:
    try:
        return parse_date(raw.strip())
    except ValueError:
        return None


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """Parse an optional `YYYY-MM-DD` query value; an invalid value raises ValidationFailed."""
    if raw is None:
        return None
    value = _parse_date_or_none(raw)
    if value is None:
        raise ValidationFailed.single(name, DATE_FORMAT_PROBLEM)
    return value


def required_date(name: str, raw: str | None, problems: list[dict[str, str]]) -> datetime.date | None:
    """Parse a required `YYYY-MM-DD` query value; a missing or invalid value is recorded in `problems`."""
    if raw is None:
        problems.append({"field": name, "problem": REQUIRED_PROBLEM})
        return None
    value = _parse_date_or_none(raw)
    if value is None:
        problems.append({"field": name, "problem": DATE_FORMAT_PROBLEM})
    return value


def csv_response(text: str) -> Response:
    return Response(content=text.encode("utf-8"), media_type=CSV_TYPE)


def search_needle(q: str | None) -> str:
    """The normalized text of a `q` search parameter; empty when there is nothing to search for."""
    return normalize(q.strip()) if q is not None else ""


def paginate_matching(
    db: Session,
    stmt: sa.Select[tuple[T]],
    page: PageDep,
    needle: str,
    matches: Callable[[T, str], bool],
    convert: Callable[[T], R],
) -> Page[R]:
    """Filter the rows in memory with `matches(row, needle)`, then paginate the converted rows.

    Case-insensitive matching follows LIB-COM-30, which SQLite cannot do for Turkish letters.
    """
    return paginate_sequence([convert(row) for row in db.scalars(stmt) if matches(row, needle)], page)
