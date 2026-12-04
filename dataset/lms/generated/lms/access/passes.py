"""Day passes for visitors: sell, cancel, expire and list."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.common import branch_inactive, get_or_404, not_found, record_event
from lms.access.models import PASS_CANCELLED, PASS_UNUSED, DayPass
from lms.access.occupancy import settings_of
from lms.access.rules import DAY_PASS_LIMIT
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict
from lms.core.money import format_amount


def get_pass_or_404(db: Session, pass_id: int) -> DayPass:
    return get_or_404(db, DayPass, pass_id, label="Day pass", resource="day_pass")


def get_pass_by_code_or_404(db: Session, code: str) -> DayPass:
    day_pass = db.scalar(sa.select(DayPass).where(DayPass.code == code))
    if day_pass is None:
        raise not_found("Day pass", "day_pass", "code", code)
    return day_pass


def _pass_code(branch: Branch, day: datetime.date, number: int) -> str:
    """The code of the ``number``-th pass of the branch for the day."""
    return f"DP-{branch.code}-{day.strftime('%Y%m%d')}-{number}"


def _sold_today(db: Session, branch_id: int, today: datetime.date) -> int:
    """The passes of the branch that are valid today, whatever their status."""
    stmt = (
        sa.select(sa.func.count())
        .select_from(DayPass)
        .where(DayPass.branch_id == branch_id, DayPass.valid_on == today)
    )
    return db.scalar(stmt) or 0


def sell_pass(db: Session, now: datetime.datetime, actor: User, branch: Branch, visitor_name: str) -> DayPass:
    """Sell a pass that is valid today. The branch must be active, sell passes, and be below its daily limit."""
    today = now.date()
    if not branch.is_active:
        raise branch_inactive(branch).conflict()
    values = settings_of(db, branch.id)
    if not values.day_passes:
        raise Conflict("Day passes are disabled at this branch", code="DAY_PASSES_DISABLED")
    sold = _sold_today(db, branch.id, today)
    if sold >= DAY_PASS_LIMIT:
        raise Conflict(
            "The day pass limit of the branch is reached",
            code="DAY_PASS_LIMIT_REACHED",
            details={"limit": DAY_PASS_LIMIT},
        )
    day_pass = DayPass(
        code=_pass_code(branch, today, sold + 1),
        branch_id=branch.id,
        visitor_name=visitor_name,
        valid_on=today,
        price=values.day_pass_price,
        status=PASS_UNUSED,
        sold_at=now,
        sold_by=actor.id,
    )
    db.add(day_pass)
    db.flush()
    record_event(
        db,
        now,
        actor,
        "day_pass_sold",
        "day_pass",
        day_pass.id,
        {
            "code": day_pass.code,
            "branch_id": branch.id,
            "visitor_name": visitor_name,
            "price": format_amount(day_pass.price),
        },
    )
    return day_pass


def cancel_pass(db: Session, now: datetime.datetime, actor: User, day_pass: DayPass) -> DayPass:
    """Cancel a pass that is not used yet."""
    if day_pass.status != PASS_UNUSED:
        raise Conflict("The day pass cannot be cancelled", code="PASS_NOT_USABLE", details={"status": day_pass.status})
    day_pass.status = PASS_CANCELLED
    record_event(
        db,
        now,
        actor,
        "day_pass_cancelled",
        "day_pass",
        day_pass.id,
        {"code": day_pass.code, "branch_id": day_pass.branch_id},
    )
    return day_pass


def expire_passes(db: Session, today: datetime.date) -> int:
    """``unused`` passes with ``valid_on`` before today become ``cancelled``."""
    passes = db.scalars(sa.select(DayPass).where(DayPass.status == PASS_UNUSED, DayPass.valid_on < today)).all()
    for day_pass in passes:
        day_pass.status = PASS_CANCELLED
    db.flush()
    return len(passes)


def list_stmt(
    *, branch_id: int | None = None, valid_on: datetime.date | None = None, status: str | None = None
) -> sa.Select[tuple[DayPass]]:
    """Day passes, newest first, filtered by branch, valid date and status."""
    stmt = sa.select(DayPass).order_by(DayPass.id.desc())
    if branch_id is not None:
        stmt = stmt.where(DayPass.branch_id == branch_id)
    if valid_on is not None:
        stmt = stmt.where(DayPass.valid_on == valid_on)
    if status is not None:
        stmt = stmt.where(DayPass.status == status)
    return stmt
