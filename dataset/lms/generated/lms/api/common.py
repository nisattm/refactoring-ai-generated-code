"""Helpers shared by the routers of the API layer.

Every router used to carry its own copy of these helpers. They are collected here so that a rule
(who may see a member's data, how a date parameter is parsed, how a page is built) is written once.
The message texts that differ from router to router are passed in by the caller.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Callable, Iterable
from typing import Annotated, Any, TypeVar, overload

import sqlalchemy as sa
from fastapi import Depends, Path, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.auth.deps import Principal, require_roles
from lms.core.clock import local_now, today
from lms.core.errors import Forbidden, NotFound, ValidationFailed, reference_not_found
from lms.core.pagination import Page, PageParams, paginate, paginate_sequence
from lms.core.settings import Settings
from lms.core.text import normalize
from lms.core.timeutil import parse_date
from lms.members.models import Member

T = TypeVar("T")
M = TypeVar("M")
S = TypeVar("S")

# --- path parameters and dependencies ------------------------------------------------------------

PositiveId = Annotated[int, Path(ge=1)]
MemberOnly = Annotated[Principal, Depends(require_roles("member"))]

# --- constants -------------------------------------------------------------------------------------

CSV_TYPE = "text/csv; charset=utf-8"
DATE_FORMAT_PROBLEM = "expected a valid date in the form YYYY-MM-DD"
REQUIRED_PROBLEM = "field required"
NULL_PROBLEM = "value must not be null"
NO_MEMBER_RECORD = "The authenticated user has no member record"

#: A date range that may span a whole leap year, both ends included (``(to - from).days <= 365``).
MAX_RANGE_DAYS = 365
RANGE_TOO_LONG = "the range must not be longer than 366 days including both ends"

#: Bounds of the ``year`` query parameter of the donation reports and lists.
MIN_REPORT_YEAR = 2000
MAX_REPORT_YEAR = 2100

#: ``response_model_exclude_unset=True`` as a route keyword (``@router.get(..., **UNSET_ROUTE)``).
UNSET_ROUTE: dict[str, Any] = {"response_model_exclude_unset": True}

# --- request context ---------------------------------------------------------------------------------


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


def now_of(request: Request) -> datetime.datetime:
    """The current local time of the application clock."""
    return local_now(settings_of(request).clock)


def today_of(request: Request) -> datetime.date:
    """The current local date of the application clock (LIB-COM-02)."""
    return today(settings_of(request).clock)


def no_content() -> Response:
    return Response(status_code=204)


def year_or_current(request: Request, year: int | None) -> int:
    """The ``year`` parameter, or the current year when it was omitted."""
    return year if year is not None else today_of(request).year


# --- who is acting -------------------------------------------------------------------------------------


def is_member(principal: Principal) -> bool:
    return principal.user.role == "member"


def is_staff(principal: Principal) -> bool:
    return principal.user.role != "member"


def cancel_reason(principal: Principal) -> str:
    """The reason recorded when a request is cancelled by a member or by the staff."""
    return "member_request" if is_member(principal) else "staff_request"


def require_own(principal: Principal, member_id: int, message: str) -> None:
    """LIB-AUTH-25: a member may only address their own data; staff may address everyone's."""
    if is_member(principal) and principal.user.member_id != member_id:
        raise Forbidden(message)


def own_member_id(principal: Principal, message: str = NO_MEMBER_RECORD) -> int:
    """The id of the member record behind a ``member`` user."""
    member_id = principal.user.member_id
    if member_id is None:
        raise Forbidden(message)
    return member_id


def acting_member_id(
    principal: Principal,
    sent_id: int | None,
    *,
    member_sent: str,
    staff_missing: str = "member_id is required for librarians and admins",
    field: str = "member_id",
    no_record: str = NO_MEMBER_RECORD,
) -> int:
    """The member an action is for: members act for themselves, librarians and admins name the member.

    A member must not send ``sent_id`` (422 with ``member_sent``); staff must send it (422 with
    ``staff_missing``). A member user without a member record is refused with 403.
    """
    if is_member(principal):
        if sent_id is not None:
            raise ValidationFailed.single(field, member_sent)
        return own_member_id(principal, no_record)
    if sent_id is None:
        raise ValidationFailed.single(field, staff_missing)
    return sent_id


# --- lookups and errors -------------------------------------------------------------------------------


def not_found(resource: str, resource_id: Any = None, *, message: str | None = None, **details: Any) -> NotFound:
    """``404 NOT_FOUND`` for a resource, usually addressed by its id.

    The default message is ``"<Resource> <id> does not exist"`` and the details are
    ``{"resource": resource, "id": id}`` (no ``id`` when ``resource_id`` is ``None``); extra keyword
    arguments are added to the details.
    """
    text = message if message is not None else f"{resource.capitalize()} {resource_id} does not exist"
    found: dict[str, Any] = {"resource": resource}
    if resource_id is not None:
        found["id"] = resource_id
    return NotFound(text, details={**found, **details})


def get_or_reference_404(db: Session, model: type[M], field: str, value: Any) -> M:
    """A row named in a request body or query: ``404 NOT_FOUND`` when missing (LIB-COM-29)."""
    found = db.get(model, value)
    if found is None:
        raise reference_not_found(field, value)
    return found


def own_member(db: Session, principal: Principal, message: str = NO_MEMBER_RECORD) -> Member:
    """The member row behind a ``member`` user; 403 when there is none."""
    member_id = principal.user.member_id
    member = db.get(Member, member_id) if member_id is not None else None
    if member is None:
        raise Forbidden(message)
    return member


def require_exactly_one(first: tuple[str, object], second: tuple[str, object], message: str | None = None) -> None:
    """422 on the name of ``first`` unless exactly one of the two values was sent."""
    (first_name, first_value), (second_name, second_value) = first, second
    if (first_value is None) == (second_value is None):
        text = message if message is not None else f"exactly one of {first_name} and {second_name} is required"
        raise ValidationFailed.single(first_name, text)


# --- request bodies --------------------------------------------------------------------------------------


def changed_fields(body: BaseModel) -> dict[str, Any]:
    """The values of the fields a PATCH body actually contains."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def all_fields(body: BaseModel) -> dict[str, Any]:
    """The parsed values of a request body (``model_dump`` would serialize amounts to strings)."""
    return {name: getattr(body, name) for name in type(body).model_fields}


def reject_nulls(fields: dict[str, Any], names: Iterable[str] | None = None, exempt: Iterable[str] = ()) -> None:
    """422 for every sent field (of ``names``, default all) whose value is null, except ``exempt``."""
    candidates = fields if names is None else [name for name in names if name in fields]
    skipped = set(exempt)
    nulls = [name for name in candidates if fields[name] is None and name not in skipped]
    if nulls:
        raise ValidationFailed([{"field": name, "problem": NULL_PROBLEM} for name in nulls])


# --- dates ---------------------------------------------------------------------------------------------


def collect_date(problems: list[dict[str, str]], name: str, raw: str | None, *, required: bool = True) -> datetime.date | None:
    """Parse a ``YYYY-MM-DD`` parameter; a problem is appended (not raised) when it is wrong."""
    if raw is None:
        if required:
            problems.append({"field": name, "problem": REQUIRED_PROBLEM})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": DATE_FORMAT_PROBLEM})
        return None


def optional_date(name: str, raw: str | None) -> datetime.date | None:
    """An optional ``YYYY-MM-DD`` parameter; 422 when it is present and wrong."""
    problems: list[dict[str, str]] = []
    value = collect_date(problems, name, raw, required=False)
    if problems:
        raise ValidationFailed(problems)
    return value


def check_range(start: datetime.date, end: datetime.date, *, max_days: int, too_long: str = RANGE_TOO_LONG) -> None:
    """422 when ``start`` is after ``end`` or ``end`` is more than ``max_days`` days after ``start``."""
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days > max_days:
        raise ValidationFailed.single("to", too_long)


def required_date_range(
    first: str | None, to: str | None, *, max_days: int = MAX_RANGE_DAYS, too_long: str = RANGE_TOO_LONG
) -> tuple[datetime.date, datetime.date]:
    """The required ``from`` and ``to`` parameters: every invalid one is reported, then the range is checked."""
    problems: list[dict[str, str]] = []
    start = collect_date(problems, "from", first)
    end = collect_date(problems, "to", to)
    if start is None or end is None:
        raise ValidationFailed(problems)
    check_range(start, end, max_days=max_days, too_long=too_long)
    return start, end


_INT_RE = re.compile(r"^[+-]?\d+$")


class Params:
    """Collects parse problems so that every invalid parameter is reported (LIB-CORE-06)."""

    def __init__(self) -> None:
        self.problems: list[dict[str, str]] = []

    def date(self, name: str, raw: str | None) -> datetime.date | None:
        return collect_date(self.problems, name, raw)

    def integer(self, name: str, raw: str | None, low: int, high: int) -> int | None:
        if raw is None:
            self.problems.append({"field": name, "problem": REQUIRED_PROBLEM})
            return None
        text = raw.strip()
        if not _INT_RE.match(text) or not low <= int(text) <= high:
            self.problems.append({"field": name, "problem": f"expected an integer between {low} and {high}"})
            return None
        return int(text)

    @overload
    def check(self, first: T | None) -> T: ...

    @overload
    def check(self, first: T | None, second: S | None) -> tuple[T, S]: ...

    def check(self, *values: Any) -> Any:
        """Raise all collected problems; otherwise return the (now certainly present) values."""
        if self.problems:
            raise ValidationFailed(self.problems)
        return values[0] if len(values) == 1 else values


# --- listing -------------------------------------------------------------------------------------------


def apply_filters(stmt: sa.Select[Any], *filters: tuple[Any, Any]) -> sa.Select[Any]:
    """Add ``column == value`` for every ``(column, value)`` pair whose value is not ``None``."""
    for column, value in filters:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


def page_of(
    params: PageParams, items: list[Any], total: int, *, page_type: type[BaseModel] = Page, **extra: Any
) -> Any:
    """A page object of ``page_type`` (``Page`` or a subclass with more fields, given as ``extra``)."""
    return page_type(items=items, page=params.page, page_size=params.page_size, total=total, **extra)


def paginate_mapped(
    source: Page[Any],
    convert_items: Callable[[list[Any]], list[Any]] = lambda items: items,
    *,
    page_type: type[BaseModel] = Page,
    **extra: Any,
) -> Any:
    """The page ``source`` with its items converted (all at once); other page fields are kept."""
    return page_type(
        items=convert_items(source.items),
        page=source.page,
        page_size=source.page_size,
        total=source.total,
        **extra,
    )


def paginate_rows(
    db: Session,
    stmt: sa.Select[Any],
    params: PageParams,
    convert: Callable[[Any], Any],
    *,
    page_type: type[BaseModel] = Page,
) -> Any:
    """Paginate a statement that selects several columns or entities, one result row per item."""
    total = db.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.execute(stmt.limit(params.page_size).offset(params.offset)).all()
    return page_of(params, [convert(row) for row in rows], total, page_type=page_type)


def search_needle(query: str | None) -> str:
    """LIB-COM-30: the normalized search text (empty when there is none)."""
    return normalize(query.strip()) if query is not None else ""


def search_page(
    db: Session,
    stmt: sa.Select[Any],
    params: PageParams,
    needle: str,
    matches: Callable[[Any, str], bool],
    convert: Callable[[Any], T],
) -> Page[T]:
    """Paginate ``stmt``; with a ``needle`` only the rows for which ``matches(row, needle)`` are kept.

    Case-insensitive matching follows LIB-COM-30, which SQLite cannot do for Turkish letters, so the
    filter runs in memory.
    """
    if not needle:
        return paginate(db, stmt, params, convert)
    found = [convert(row) for row in db.scalars(stmt) if matches(row, needle)]
    return paginate_sequence(found, params)
