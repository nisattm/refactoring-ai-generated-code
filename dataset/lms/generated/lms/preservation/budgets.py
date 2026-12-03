"""Budgets, inspections and their effects."""

from __future__ import annotations

import datetime
from decimal import Decimal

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
from lms.preservation.common import build_out
from lms.preservation.models import Budget, Inspection
from lms.preservation.schemas import BudgetOut, InspectionOut


def budget_out(db: Session, budget: Budget) -> BudgetOut:
    committed, spent = usage.budget_totals(db, budget.branch_id, budget.year)
    return build_out(
        BudgetOut,
        budget,
        amount=format_amount(budget.amount),
        committed=format_amount(committed),
        spent=format_amount(spent),
        available=format_amount(usage.budget_available(budget, committed, spent)),
    )


def _upsert_budget(db: Session, branch_id: int, year: int, amount: Decimal) -> tuple[Budget, Decimal | None]:
    """Create the budget of the branch and year or change its amount; return it with the old amount (or ``None``)."""
    budget = usage.budget_of(db, branch_id, year)
    if budget is None:
        budget = Budget(branch_id=branch_id, year=year, amount=amount)
        db.add(budget)
        old_amount = None
    else:
        old_amount = budget.amount
        budget.amount = amount
    db.flush()
    return budget, old_amount


def _event(db: Session, now: datetime.datetime, actor: User, budget: Budget, old_amount: Decimal | None) -> None:
    record(
        db,
        at=now,
        event="preservation_budget_set",
        actor_user_id=actor.id,
        entity_type="preservation_budget",
        entity_id=budget.id,
        details={
            "branch_id": budget.branch_id,
            "year": budget.year,
            "amount": format_amount(budget.amount),
            "old_amount": format_amount(old_amount) if old_amount is not None else None,
        },
    )


def set_budget(
    db: Session, now: datetime.datetime, actor: User, branch_id: int, year: int, amount: Decimal
) -> Budget:
    require_active_branch(db, "branch_id", branch_id)
    committed, spent = usage.budget_totals(db, branch_id, year)
    if amount < committed + spent:
        raise Conflict(
            "The budget cannot be lower than the amount already used",
            code="BUDGET_BELOW_USED",
            details={"used": format_amount(committed + spent)},
        )
    budget, old_amount = _upsert_budget(db, branch_id, year, amount)
    _event(db, now, actor, budget, old_amount)
    return budget


def inspection_out(inspection: Inspection) -> InspectionOut:
    return build_out(InspectionOut, inspection, inspected_at=format_datetime(inspection.inspected_at))


def inspect_copy(
    db: Session, now: datetime.datetime, actor: User, copy: Copy, condition: str, note: str
) -> Inspection:
    if copy.status in rules.UNINSPECTABLE_COPY_STATUSES:
        raise invalid_status(copy, "inspection")
    inspection = Inspection(
        copy_id=copy.id, condition=condition, note=note, inspected_by=actor.id, inspected_at=now
    )
    db.add(inspection)
    old = copy.condition
    copy.condition = condition
    db.flush()
    record(
        db,
        at=now,
        event="copy_inspected",
        actor_user_id=actor.id,
        entity_type="copy",
        entity_id=copy.id,
        details={"inspection_id": inspection.id, "condition": {"old": old, "new": condition}, "note": note},
    )
    return inspection


def inspections_stmt(copy_id: int) -> sa.Select[tuple[Inspection]]:
    return (
        sa.select(Inspection)
        .where(Inspection.copy_id == copy_id)
        .order_by(Inspection.inspected_at.desc(), Inspection.id.desc())
    )
