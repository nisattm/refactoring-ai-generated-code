"""Budgets, inspections and their effects (LIB-PRE-01 to LIB-PRE-07, LIB-PRE-31)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.service import require_active_branch
from lms.catalog.models import Copy
from lms.catalog.status import invalid_status
from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.core.timeutil import format_datetime
from lms.preservation import rules, usage
from lms.preservation.common import plain_fields
from lms.preservation.models import Budget, Inspection
from lms.preservation.schemas import BudgetOut, InspectionOut


def _event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    entity_type: str,
    entity_id: int,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def budget_out(db: Session, budget: Budget) -> BudgetOut:
    """LIB-PRE-02."""
    committed, spent = usage.budget_totals(db, budget.branch_id, budget.year)
    return BudgetOut(
        **plain_fields(budget, ("branch_id", "year")),
        amount=format_amount(budget.amount),
        committed=format_amount(committed),
        spent=format_amount(spent),
        available=format_amount(budget.available(committed, spent)),
    )


def _upsert_budget(db: Session, branch_id: int, year: int, amount: Decimal) -> tuple[Budget, Decimal | None]:
    """Create the budget of the branch and year or change its amount; returns it with the old amount (if any)."""
    budget = usage.budget_of(db, branch_id, year)
    old_amount = budget.amount if budget is not None else None
    if budget is None:
        budget = Budget(branch_id=branch_id, year=year, amount=amount)
        db.add(budget)
    else:
        budget.amount = amount
    db.flush()
    return budget, old_amount


def set_budget(
    db: Session, now: datetime.datetime, actor: User, branch_id: int, year: int, amount: Decimal
) -> Budget:
    """LIB-PRE-01, LIB-PRE-03, LIB-PRE-31."""
    require_active_branch(db, "branch_id", branch_id)
    committed, spent = usage.budget_totals(db, branch_id, year)
    if amount < committed + spent:
        raise Conflict(
            "The budget cannot be lower than the amount already used",
            code="BUDGET_BELOW_USED",
            details={"used": format_amount(committed + spent)},
        )
    budget, old_amount = _upsert_budget(db, branch_id, year, amount)
    _event(
        db,
        now,
        actor,
        "preservation_budget_set",
        "preservation_budget",
        budget.id,
        {
            "branch_id": branch_id,
            "year": year,
            "amount": format_amount(amount),
            "old_amount": format_amount(old_amount) if old_amount is not None else None,
        },
    )
    return budget


def inspection_out(inspection: Inspection) -> InspectionOut:
    return InspectionOut(
        **plain_fields(inspection, ("id", "copy_id", "condition", "note", "inspected_by")),
        inspected_at=format_datetime(inspection.inspected_at),
    )


def inspect_copy(
    db: Session, now: datetime.datetime, actor: User, copy: Copy, condition: str, note: str
) -> Inspection:
    """LIB-PRE-04."""
    if copy.status in rules.UNINSPECTABLE_COPY_STATUSES:
        raise invalid_status(copy, "inspection")
    inspection = Inspection(
        copy_id=copy.id, condition=condition, note=note, inspected_by=actor.id, inspected_at=now
    )
    db.add(inspection)
    old = copy.condition
    copy.condition = condition
    db.flush()
    _event(
        db,
        now,
        actor,
        "copy_inspected",
        "copy",
        copy.id,
        {"inspection_id": inspection.id, "condition": {"old": old, "new": condition}, "note": note},
    )
    return inspection


def inspections_stmt(copy_id: int) -> sa.Select[tuple[Inspection]]:
    """LIB-PRE-05."""
    return (
        sa.select(Inspection)
        .where(Inspection.copy_id == copy_id)
        .order_by(Inspection.inspected_at.desc(), Inspection.id.desc())
    )
