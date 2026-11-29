"""Report endpoints (section 16). Only for librarians and admins."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy.orm import Session

from lms.api.common import collect_required_date, csv_response, settings_of, today_of
from lms.auth.deps import StaffOnly
from lms.core.db import SessionDep
from lms.core.errors import ValidationFailed
from lms.core.money import format_amount
from lms.core.pagination import PageDep, PageParams
from lms.reports import service
from lms.reports.schemas import (
    InventoryOut,
    MonthlySummaryOut,
    MostBorrowedOut,
    OverdueItemOut,
    OverduePage,
)

router = APIRouter(prefix="/reports", tags=["reports"])

# A range of N days between ``from`` and ``to`` spans N + 1 calendar days when both ends count.
MAX_SPAN_DAYS = 365
MAX_RANGE_DAYS_INCLUSIVE = MAX_SPAN_DAYS + 1
MOST_BORROWED_COLUMNS = ("rank", "book_id", "title", "isbn", "loan_count")
OVERDUE_COLUMNS = tuple(OverdueItemOut.model_fields)

Format = Literal["json", "csv"]


def _csv_response(columns: tuple[str, ...], items: list) -> Response:
    return csv_response(service.to_csv(columns, (item.model_dump() for item in items)))


def _parse_range(first: str | None, to: str | None) -> tuple[datetime.date, datetime.date]:
    """Validate the required ``from``/``to`` dates: both valid, ordered and within the span limit."""
    problems: list[dict[str, str]] = []
    start = collect_required_date("from", first, problems)
    end = collect_required_date("to", to, problems)
    if start is None or end is None:
        raise ValidationFailed(problems)
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days > MAX_SPAN_DAYS:
        raise ValidationFailed.single(
            "to", f"the range must not be longer than {MAX_RANGE_DAYS_INCLUSIVE} days including both ends"
        )
    return start, end


def _check_not_future_month(year: int, month: int, today: datetime.date) -> None:
    if (year, month) > (today.year, today.month):
        raise ValidationFailed.single("month", "the month must not be after the current month")


def _overdue_csv(
    db: Session, day: datetime.date, holidays: Container[datetime.date], branch_id: int | None
) -> Response:
    """All overdue items as CSV; ``None`` as the page selects every item instead of one page."""
    return _csv_response(OVERDUE_COLUMNS, service.overdue_items(db, day, holidays, branch_id, None))


def _overdue_page(
    db: Session,
    day: datetime.date,
    holidays: Container[datetime.date],
    branch_id: int | None,
    page: PageParams,
) -> OverduePage:
    total, total_accrued = service.overdue_total(db, day, holidays, branch_id)
    items = service.overdue_items(db, day, holidays, branch_id, page)
    return OverduePage(
        items=items,
        page=page.page,
        page_size=page.page_size,
        total=total,
        total_accrued=format_amount(total_accrued),
    )


@router.get("/most-borrowed", response_model=MostBorrowedOut, response_model_by_alias=True)
def most_borrowed(
    db: SessionDep,
    _: StaffOnly,
    first: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    format: Annotated[Format, Query()] = "json",
) -> MostBorrowedOut | Response:
    start, end = _parse_range(first, to)
    items = service.most_borrowed(db, start, end, branch_id, limit)
    if format == "csv":
        return _csv_response(MOST_BORROWED_COLUMNS, items)
    return MostBorrowedOut(**{"from": start.isoformat()}, to=end.isoformat(), branch_id=branch_id, items=items)


@router.get("/overdue", response_model=OverduePage)
def overdue(
    request: Request,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    branch_id: Annotated[int | None, Query()] = None,
    format: Annotated[Format, Query()] = "json",
) -> OverduePage | Response:
    day = today_of(request)
    holidays = settings_of(request).holidays
    if format == "csv":
        return _overdue_csv(db, day, holidays, branch_id)
    return _overdue_page(db, day, holidays, branch_id, page)


@router.get("/monthly-summary", response_model=MonthlySummaryOut)
def monthly_summary(
    request: Request,
    db: SessionDep,
    _: StaffOnly,
    year: Annotated[int, Query(ge=1900, le=2100)],
    month: Annotated[int, Query(ge=1, le=12)],
    branch_id: Annotated[int | None, Query()] = None,
) -> MonthlySummaryOut:
    _check_not_future_month(year, month, today_of(request))
    return service.monthly_summary(db, year, month, branch_id)


@router.get("/inventory", response_model=InventoryOut)
def inventory(db: SessionDep, _: StaffOnly, branch_id: Annotated[int | None, Query()] = None) -> InventoryOut:
    return InventoryOut(items=service.inventory(db, branch_id))
