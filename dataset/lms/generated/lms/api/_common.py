"""Helpers shared by the routers of the API layer.

Every helper that raises takes the wording of its error message as a parameter wherever the routers
differ, so each router keeps its own messages.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Collection, Iterable
from typing import Annotated, Any, TypeVar

import sqlalchemy as sa
from fastapi import Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.auth.deps import Principal, require_roles
from lms.core.clock import LOCAL_TZ, local_now
from lms.core.errors import Forbidden, NotFound, ValidationFailed, reference_not_found
from lms.core.pagination import Page, PageParams, paginate, paginate_sequence
from lms.core.settings import Settings
from lms.core.text import normalize
from lms.core.timeutil import parse_date
from lms.members.models import Member

T = TypeVar("T")
R = TypeVar("R")

MemberOnly = Annotated[Principal, Depends(require_roles("member"))]

DATE_PROBLEM = "expected a valid date in the form YYYY-MM-DD"
FIELD_REQUIRED_PROBLEM = "field required"
NULL_PROBLEM = "value must not be null"
NO_MEMBER_RECORD = "The authenticated user has no member record"
LONG_RANGE_PROBLEM = "the range must not be longer than 366 days including both ends"
DEFAULT_MAX_RANGE_DAYS = 366


# --- request context --------------------------------------------------------------------------------


def now(request: Request) -> datetime.datetime:
    """The current local time of the application clock."""
    return local_now(request.app.state.settings.clock)


def settings_and_now(request: Request) -> tuple[Settings, datetime.datetime]:
    """The settings of the application and the current local time of their clock."""
    settings: Settings = request.app.state.settings
    return settings, local_now(settings.clock)


# --- principals ---------------------------------------------------------------------------------------


def is_member(principal: Principal) -> bool:
    return principal.user.role == "member"


def is_staff(principal: Principal) -> bool:
    return principal.user.role != "member"


def own_or_staff(principal: Principal, member_id: int, message: str) -> None:
    """LIB-AUTH-25: a member may only address their own data; ``message`` is the ``403`` wording."""
    if is_member(principal) and principal.user.member_id != member_id:
        raise Forbidden(message)


def own_member_id(principal: Principal, message: str = NO_MEMBER_RECORD) -> int:
    """The member id of a ``member`` user; ``403`` when the user has no member record."""
    member_id = principal.user.member_id
    if member_id is None:
        raise Forbidden(message)
    return member_id


def own_member(db: Session, principal: Principal) -> Member:
    """The member behind a ``member`` user."""
    member = db.get(Member, principal.user.member_id) if principal.user.member_id is not None else None
    if member is None:
        raise Forbidden(NO_MEMBER_RECORD)
    return member


def check_member_id_field(
    principal: Principal,
    member_id: int | None,
    *,
    member_sent: str,
    staff_missing: str | None = None,
    field: str = "member_id",
) -> None:
    """A member must not send ``member_id``; staff must (the body field is named ``field``)."""
    if is_member(principal):
        if member_id is not None:
            raise ValidationFailed.single(field, member_sent)
    elif member_id is None:
        raise ValidationFailed.single(field, staff_missing or f"{field} is required for librarians and admins")


def resolve_member_id(
    principal: Principal,
    member_id: int | None,
    *,
    member_sent: str,
    staff_missing: str | None = None,
    no_record: str = NO_MEMBER_RECORD,
) -> int:
    """The member a request acts for: the own member of a member user, the named member for staff."""
    check_member_id_field(principal, member_id, member_sent=member_sent, staff_missing=staff_missing)
    if member_id is None:  # only a member user can get here without a member_id
        return own_member_id(principal, no_record)
    return member_id


# --- request bodies -----------------------------------------------------------------------------------


def patch_fields(body: BaseModel) -> dict[str, Any]:
    """The fields a PATCH body actually sent, with their parsed values."""
    return {name: getattr(body, name) for name in body.model_fields_set}


def all_fields(body: BaseModel) -> dict[str, Any]:
    """The parsed values of every field of a request body (``model_dump`` would serialize amounts)."""
    return {name: getattr(body, name) for name in type(body).model_fields}


def reject_null_fields(
    fields: dict[str, Any], *, only: Iterable[str] | None = None, allow: Collection[str] = ()
) -> None:
    """``422`` for every sent field that is ``null``.

    ``only`` restricts the check to the named fields; ``allow`` names the fields that may be ``null``.
    """
    names = fields if only is None else only
    nulls = [name for name in names if name not in allow and name in fields and fields[name] is None]
    if nulls:
        raise ValidationFailed([{"field": name, "problem": NULL_PROBLEM} for name in nulls])


# --- dates --------------------------------------------------------------------------------------------


def parse_optional_date(name: str, raw: str | None) -> datetime.date | None:
    """An optional ``YYYY-MM-DD`` query parameter."""
    if raw is None:
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        raise ValidationFailed.single(name, DATE_PROBLEM) from None


def parse_required_date(name: str, raw: str | None, problems: list[dict[str, str]]) -> datetime.date | None:
    """A required ``YYYY-MM-DD`` parameter; a missing or invalid one is appended to ``problems``."""
    if raw is None:
        problems.append({"field": name, "problem": FIELD_REQUIRED_PROBLEM})
        return None
    try:
        return parse_date(raw.strip())
    except ValueError:
        problems.append({"field": name, "problem": DATE_PROBLEM})
        return None


def date_range(
    first: str | None,
    to: str | None,
    *,
    max_days: int = DEFAULT_MAX_RANGE_DAYS,
    too_long: str = LONG_RANGE_PROBLEM,
) -> tuple[datetime.date, datetime.date]:
    """The required ``from`` and ``to`` parameters of a report.

    Every missing or invalid parameter is reported first, then ``from`` after ``to``, then a range of more than
    ``max_days`` days (both ends included) with the message ``too_long``.
    """
    problems: list[dict[str, str]] = []
    start = parse_required_date("from", first, problems)
    end = parse_required_date("to", to, problems)
    if start is None or end is None:
        raise ValidationFailed(problems)
    check_range(start, end, max_days=max_days, too_long=too_long)
    return start, end


def check_range(
    start: datetime.date,
    end: datetime.date,
    *,
    max_days: int = DEFAULT_MAX_RANGE_DAYS,
    too_long: str = LONG_RANGE_PROBLEM,
) -> None:
    """``422`` when ``start`` is after ``end`` or the range has more than ``max_days`` days (both ends included)."""
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days + 1 > max_days:
        raise ValidationFailed.single("to", too_long)


def local_day_bounds(
    first: datetime.date | None, last: datetime.date | None
) -> tuple[datetime.datetime | None, datetime.datetime | None]:
    """The local instants ``[lower, upper)`` covering the days ``first`` to ``last``; ``None`` means unbounded."""
    lower = datetime.datetime.combine(first, datetime.time.min, LOCAL_TZ) if first is not None else None
    upper = None
    if last is not None and last < datetime.date.max:
        upper = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, LOCAL_TZ)
    return lower, upper


# --- lookups ------------------------------------------------------------------------------------------


def not_found(resource: str, resource_id: int, label: str | None = None) -> NotFound:
    """``404`` for a resource addressed in the path; ``label`` defaults to the capitalized resource name."""
    return NotFound(
        f"{label or resource.capitalize()} {resource_id} does not exist",
        details={"resource": resource, "id": resource_id},
    )


def get_or_404(db: Session, model: type[T], resource_id: int, resource: str) -> T:
    """The row of ``model`` with the id, or ``404 NOT_FOUND`` for ``resource``."""
    row = db.get(model, resource_id)
    if row is None:
        raise not_found(resource, resource_id)
    return row


def get_or_reference_error(db: Session, model: type[T], reference_id: int, field: str) -> T:
    """The row of ``model`` named in a request body, or ``404 NOT_FOUND`` for ``field`` (LIB-COM-29)."""
    row = db.get(model, reference_id)
    if row is None:
        raise reference_not_found(field, reference_id)
    return row


# --- queries and pages --------------------------------------------------------------------------------


def where_equal(stmt: sa.Select[Any], *filters: tuple[Any, Any]) -> sa.Select[Any]:
    """Filter by ``column == value`` for every (column, value) pair whose value was sent."""
    for column, value in filters:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


def count_rows(db: Session, stmt: sa.Select[Any]) -> int:
    """The number of rows ``stmt`` selects, counted by the database."""
    return db.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0


def page_with_items(result: Page[Any], items: list[R], page_type: type[Page[Any]] = Page) -> Page[R]:
    """``result`` with its items replaced; ``page_type`` is the page class to build."""
    return page_type(items=items, page=result.page, page_size=result.page_size, total=result.total)


def page_of(result: Page[T], convert: Callable[[T], R], page_type: type[Page[Any]] = Page) -> Page[R]:
    """``result`` with every item passed through ``convert``."""
    return page_with_items(result, [convert(item) for item in result.items], page_type)


def search_page(
    db: Session,
    stmt: sa.Select[Any],
    page: PageParams,
    q: str | None,
    matches: Callable[[T, str], bool],
    convert: Callable[[T], R],
    *,
    normalized: bool = True,
    page_type: type[Page[Any]] = Page,
) -> Page[R]:
    """Page of ``stmt`` filtered by the search term ``q``.

    Case-insensitive matching follows LIB-COM-30, which SQLite cannot do for Turkish letters, so the rows are
    matched in Python by ``matches(row, term)`` when a term was sent. The term is stripped and normalized;
    with ``normalized=False`` the matcher gets ``q`` as sent (it normalizes itself) and only a blank ``q`` means
    that no term was sent.
    """
    if q is None:
        term = ""
    elif normalized:
        term = normalize(q.strip())
    else:
        term = q if q.strip() else ""
    if not term:
        return paginate(db, stmt, page, convert)
    found = [row for row in db.scalars(stmt) if matches(row, term)]
    return page_of(paginate_sequence(found, page), convert, page_type)
