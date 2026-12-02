"""Report endpoints (section 16). Only for librarians and admins."""

from __future__ import annotations

import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.api.common import csv_response, parse_date_query, settings_of, today_of
from lms.auth.deps import StaffOnly
from lms.core.db import SessionDep
from lms.core.errors import ValidationFailed
from lms.core.money import format_amount
from lms.core.pagination import PageDep
from lms.reports import service
from lms.reports.schemas import (
    InventoryOut,
    MonthlySummaryOut,
    MostBorrowedOut,
    OverdueItemOut,
    OverduePage,
)

router = APIRouter(prefix="/reports", tags=["reports"])

# Largest allowed difference between "to" and "from" in days. A difference of 365 days spans 366
# calendar days when both ends are counted, which is the figure the error message gives.
MAX_SPAN_DAYS = 365
MOST_BORROWED_COLUMNS = ("rank", "book_id", "title", "isbn", "loan_count")
OVERDUE_COLUMNS = tuple(OverdueItemOut.model_fields)

Format = Literal["json", "csv"]


def _items_csv(columns: tuple[str, ...], items: list[BaseModel]) -> Response:
    return csv_response(service.to_csv(columns, (item.model_dump() for item in items)))


def _parse_range(first: str | None, to: str | None) -> tuple[datetime.date, datetime.date]:
    """Validate the required, ordered and bounded ``from``/``to`` query values and return them as dates."""
    problems: list[dict[str, str]] = []
    start = parse_date_query("from", first, problems)
    end = parse_date_query("to", to, problems)
    if start is None or end is None:
        raise ValidationFailed(problems)
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days > MAX_SPAN_DAYS:
        raise ValidationFailed.single(
            "to", f"the range must not be longer than {MAX_SPAN_DAYS + 1} days including both ends"
        )
    return start, end


def _ensure_not_after_current_month(year: int, month: int, day: datetime.date) -> None:
    """The month must not lie after the month of ``day``."""
    if (year, month) > (day.year, day.month):
        raise ValidationFailed.single("month", "the month must not be after the current month")


def _overdue_csv(request: Request, db: Session, branch_id: int | None) -> Response:
    """Every overdue item, not just one page."""
    settings = settings_of(request)
    items = service.overdue_items(db, today_of(request), settings.holidays, branch_id, None)  # None: no paging
    return _items_csv(OVERDUE_COLUMNS, items)


def _overdue_page(request: Request, db: Session, page: PageDep, branch_id: int | None) -> OverduePage:
    """One page of overdue items together with the totals over all of them."""
    settings = settings_of(request)
    day = today_of(request)
    total, total_accrued = service.overdue_total(db, day, settings.holidays, branch_id)
    items = service.overdue_items(db, day, settings.holidays, branch_id, page)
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
        return _items_csv(MOST_BORROWED_COLUMNS, items)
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
    if format == "csv":
        return _overdue_csv(request, db, branch_id)
    return _overdue_page(request, db, page, branch_id)


@router.get("/monthly-summary", response_model=MonthlySummaryOut)
def monthly_summary(
    request: Request,
    db: SessionDep,
    _: StaffOnly,
    year: Annotated[int, Query(ge=1900, le=2100)],
    month: Annotated[int, Query(ge=1, le=12)],
    branch_id: Annotated[int | None, Query()] = None,
) -> MonthlySummaryOut:
    _ensure_not_after_current_month(year, month, today_of(request))
    return service.monthly_summary(db, year, month, branch_id)


@router.get("/inventory", response_model=InventoryOut)
def inventory(db: SessionDep, _: StaffOnly, branch_id: Annotated[int | None, Query()] = None) -> InventoryOut:
    return InventoryOut(items=service.inventory(db, branch_id))
