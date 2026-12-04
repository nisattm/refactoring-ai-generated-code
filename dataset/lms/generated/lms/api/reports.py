"""Report endpoints (section 16). Only for librarians and admins."""

from __future__ import annotations

import datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Query, Response

from lms.api.common import csv_response, required_date
from lms.api.deps import SettingsDep, TodayDep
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

# A range may cover 366 days including both ends, i.e. its end is at most 365 days after its start.
MAX_RANGE_DAYS = 366
MAX_SPAN_DAYS = MAX_RANGE_DAYS - 1
MOST_BORROWED_COLUMNS = ("rank", "book_id", "title", "isbn", "loan_count")
OVERDUE_COLUMNS = tuple(OverdueItemOut.model_fields)

Format = Literal["json", "csv"]


def _csv_response(columns: tuple[str, ...], items: list) -> Response:
    return csv_response(service.to_csv(columns, (item.model_dump() for item in items)))


def _report_range(first: str | None, to: str | None) -> tuple[datetime.date, datetime.date]:
    """The validated `from` and `to` dates of a report: both present, ordered, and not too far apart."""
    problems: list[dict[str, str]] = []
    start = required_date("from", first, problems)
    end = required_date("to", to, problems)
    if problems:
        raise ValidationFailed(problems)
    start, end = cast("datetime.date", start), cast("datetime.date", end)
    if start > end:
        raise ValidationFailed.single("from", "from must not be after to")
    if (end - start).days > MAX_SPAN_DAYS:
        raise ValidationFailed.single(
            "to", f"the range must not be longer than {MAX_RANGE_DAYS} days including both ends"
        )
    return start, end


@router.get("/most-borrowed", response_model=MostBorrowedOut, response_model_by_alias=True)
def most_borrowed(
    db: SessionDep,
    _: StaffOnly,
    first: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    format: Annotated[Format, Query()] = "json",
):
    start, end = _report_range(first, to)
    items = service.most_borrowed(db, start, end, branch_id, limit)
    if format == "csv":
        return _csv_response(MOST_BORROWED_COLUMNS, items)
    return MostBorrowedOut(**{"from": start.isoformat()}, to=end.isoformat(), branch_id=branch_id, items=items)


@router.get("/overdue", response_model=OverduePage)
def overdue(
    settings: SettingsDep,
    day: TodayDep,
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    branch_id: Annotated[int | None, Query()] = None,
    format: Annotated[Format, Query()] = "json",
):
    if format == "csv":
        return _csv_response(OVERDUE_COLUMNS, service.overdue_items(db, day, settings.holidays, branch_id, None))
    total, total_accrued = service.overdue_total(db, day, settings.holidays, branch_id)
    items = service.overdue_items(db, day, settings.holidays, branch_id, page)
    return OverduePage(
        items=items,
        page=page.page,
        page_size=page.page_size,
        total=total,
        total_accrued=format_amount(total_accrued),
    )


@router.get("/monthly-summary", response_model=MonthlySummaryOut)
def monthly_summary(
    day: TodayDep,
    db: SessionDep,
    _: StaffOnly,
    year: Annotated[int, Query(ge=1900, le=2100)],
    month: Annotated[int, Query(ge=1, le=12)],
    branch_id: Annotated[int | None, Query()] = None,
) -> MonthlySummaryOut:
    if (year, month) > (day.year, day.month):
        raise ValidationFailed.single("month", "the month must not be after the current month")
    return service.monthly_summary(db, year, month, branch_id)


@router.get("/inventory", response_model=InventoryOut)
def inventory(db: SessionDep, _: StaffOnly, branch_id: Annotated[int | None, Query()] = None) -> InventoryOut:
    return InventoryOut(items=service.inventory(db, branch_id))
