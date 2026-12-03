"""Repair jobs: creation, change, approval, sending, return, loss, listing and the periodic processing."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.service import require_active_branch
from lms.catalog.models import Book, Copy
from lms.catalog.release import release_copy
from lms.catalog.status import invalid_status, set_status
from lms.core.errors import Conflict, Forbidden, ValidationFailed
from lms.core.money import ZERO, format_amount
from lms.core.timeutil import format_datetime
from lms.preservation import rules, usage
from lms.preservation.common import (
    build_out,
    format_optional_date,
    format_optional_datetime,
    not_found,
    optional_filters,
    supplier_inactive,
)
from lms.preservation.models import Budget, RepairJob
from lms.preservation.rules import SENDABLE_COPY_STATUSES
from lms.preservation.schemas import JobOut
from lms.purchasing.models import Supplier


class ProcessResult(NamedTuple):
    """The counters of ``process``; it unpacks like a plain tuple."""

    overdue: int
    newly_overdue: int
    expired_requests: int


def get_job_or_404(db: Session, job_id: int) -> RepairJob:
    job = db.get(RepairJob, job_id)
    if job is None:
        raise not_found("repair_job", "Repair job", job_id)
    return job


def invalid_job_status(job: RepairJob, action: str) -> Conflict:
    return Conflict(
        f"Repair job {job.id} has status {job.status}: {action} is not allowed",
        code="INVALID_JOB_STATUS",
        details={"id": job.id, "status": job.status},
    )


def claim_amount(job: RepairJob, price: Decimal) -> str | None:
    """The amount claimed from the supplier for a lost copy: its price; nothing for an in-house job."""
    return format_amount(price) if job.provider == rules.PROVIDER_SUPPLIER else None


def job_out(db: Session, job: RepairJob, today: datetime.date) -> JobOut:
    barcode, price, title = db.execute(
        sa.select(Copy.barcode, Copy.price, Book.title)
        .outerjoin(Book, Book.id == Copy.book_id)
        .where(Copy.id == job.copy_id)
    ).one()
    return build_out(
        JobOut,
        job,
        barcode=barcode,
        book_title=title or "",
        estimated_cost=format_amount(job.estimated_cost),
        actual_cost=format_amount(job.actual_cost) if job.actual_cost is not None else None,
        requested_at=format_datetime(job.requested_at),
        approved_at=format_optional_datetime(job.approved_at),
        sent_at=format_optional_datetime(job.sent_at),
        returned_at=format_optional_datetime(job.returned_at),
        due_back=format_optional_date(job.due_back),
        overdue_marked_at=format_optional_datetime(job.overdue_marked_at),
        is_overdue=job.is_overdue(today),
        claim_amount=claim_amount(job, price) if job.status == rules.STATUS_LOST else None,
    )


def _missing(field: str, what: str, entity_id: int) -> dict[str, str]:
    """The problem entry of a ``422`` for a referenced entity that does not exist."""
    return {"field": field, "problem": f"{what} {entity_id} does not exist"}


def _require_supplier(db: Session, supplier_id: int | None) -> Supplier | None:
    if supplier_id is None:
        return None
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise ValidationFailed([_missing("supplier_id", "supplier", supplier_id)])
    return supplier


def _require_copy_and_supplier(db: Session, copy_id: int, supplier_id: int | None) -> tuple[Copy, Supplier | None]:
    """Look up the copy and the optional supplier; all missing ones are reported together."""
    copy = db.get(Copy, copy_id)
    supplier = db.get(Supplier, supplier_id) if supplier_id is not None else None
    problems: list[dict[str, str]] = []
    if copy is None:
        problems.append(_missing("copy_id", "copy", copy_id))
    if supplier_id is not None and supplier is None:
        problems.append(_missing("supplier_id", "supplier", supplier_id))
    if copy is None or problems:
        raise ValidationFailed(problems)
    return copy, supplier


def _check_supplier_active(supplier: Supplier | None) -> None:
    if supplier is not None and not supplier.is_active:
        raise supplier_inactive(supplier)


def _details(job: RepairJob) -> dict[str, Any]:
    return {
        "copy_id": job.copy_id,
        "branch_id": job.branch_id,
        "kind": job.kind,
        "provider": job.provider,
        "supplier_id": job.supplier_id,
        "priority": job.priority,
        "estimated_cost": format_amount(job.estimated_cost),
    }


def _emit(
    db: Session, now: datetime.datetime, actor: User, event: str, job: RepairJob, **extra: Any
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="repair_job",
        entity_id=job.id,
        details={**_details(job), **extra},
    )


def create_job(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    copy_id: int,
    kind: str,
    provider: str,
    supplier_id: int | None,
    priority: str,
    estimated_cost: Decimal,
    note: str,
) -> RepairJob:
    copy, supplier = _require_copy_and_supplier(db, copy_id, supplier_id)
    branch_id = copy.current_branch_id
    if copy.status not in SENDABLE_COPY_STATUSES or branch_id is None:
        raise invalid_status(copy, "a repair job")
    usage.require_no_open_job(db, copy.id)
    _check_supplier_active(supplier)
    require_active_branch(db, "copy_id", branch_id)

    job = RepairJob(
        copy_id=copy.id,
        branch_id=branch_id,
        kind=kind,
        provider=provider,
        supplier_id=supplier_id,
        priority=priority,
        estimated_cost=estimated_cost,
        status=rules.STATUS_REQUESTED,
        loan_id=usage.damage_loan_id(db, copy),
        note=note,
        requested_at=now,
    )
    db.add(job)
    db.flush()
    _emit(db, now, actor, "repair_job_created", job, loan_id=job.loan_id)
    return job


def _check_supplier_rule(provider: str, supplier_id: int | None) -> None:
    try:
        rules.check_supplier_rule(provider, supplier_id)
    except ValueError as exc:
        raise ValidationFailed.single("supplier_id", str(exc)) from None


def _format_diff(diff: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The old and new values of each changed field as shown in the audit log (money as text)."""

    def shown(field: str, value: Any) -> Any:
        return format_amount(value) if field == "estimated_cost" else value

    return {field: {side: shown(field, value) for side, value in sides.items()} for field, sides in diff.items()}


def update_job(db: Session, now: datetime.datetime, actor: User, job: RepairJob, fields: dict[str, Any]) -> RepairJob:
    provider = fields.get("provider", job.provider)
    supplier_id = fields["supplier_id"] if "supplier_id" in fields else job.supplier_id
    _check_supplier_rule(provider, supplier_id)
    supplier = _require_supplier(db, supplier_id)
    if not job.is_requested:
        raise invalid_job_status(job, "change")
    _check_supplier_active(supplier)

    old = {name: getattr(job, name) for name in fields}
    diff = changes(old, fields)
    for name, value in fields.items():
        setattr(job, name, value)
    _emit(db, now, actor, "repair_job_updated", job, changes=_format_diff(diff))
    return job


def _budget_limit(budget: Budget,committed: Decimal, spent: Decimal, priority: str) -> tuple[Decimal, Decimal]:
    """The available budget and the largest estimate that may be approved (an urgent job may exceed the budget)."""
    available = usage.budget_available(budget, committed, spent)
    margin = budget.amount * rules.URGENT_MARGIN if priority == rules.PRIORITY_URGENT else ZERO
    return available, available + margin


def approve_job(db: Session, now: datetime.datetime, actor: User, job: RepairJob) -> RepairJob:
    if job.estimated_cost > rules.APPROVAL_LIMIT and actor.role != rules.ADMIN_ROLE:
        raise Forbidden(f"Only an admin approves a job above {format_amount(rules.APPROVAL_LIMIT)}")
    if not job.is_requested:
        raise invalid_job_status(job, "approval")
    year = now.year
    budget = usage.budget_of(db, job.branch_id, year)
    if budget is None:
        raise Conflict(
            "The branch has no preservation budget for this year",
            code="NO_PRESERVATION_BUDGET",
            details={"branch_id": job.branch_id, "year": year},
        )
    committed, spent = usage.budget_totals(db, job.branch_id, year)
    available, limit = _budget_limit(budget, committed, spent, job.priority)
    if job.estimated_cost > limit:
        raise Conflict(
            "The estimated cost exceeds the available budget",
            code="BUDGET_EXCEEDED",
            details={"available": format_amount(available)},
        )
    job.status = rules.STATUS_APPROVED
    job.approved_at = now
    _emit(db, now, actor, "repair_job_approved", job, budget_year=year)
    return job


def cancel_job(db: Session, now: datetime.datetime, actor: User, job: RepairJob) -> RepairJob:
    if not job.is_cancellable:
        raise invalid_job_status(job, "cancellation")
    job.status = rules.STATUS_CANCELLED
    job.cancel_reason = rules.CANCEL_STAFF
    _emit(db, now, actor, "repair_job_cancelled", job, cancel_reason=rules.CANCEL_STAFF)
    return job


def start_repair(db: Session, now: datetime.datetime, job: RepairJob, shipment_id: int | None = None) -> None:
    """The effects of sending an ``approved`` job: it is sent and its copy goes to repair."""
    copy = db.get_one(Copy, job.copy_id)
    if copy.status not in SENDABLE_COPY_STATUSES:
        raise invalid_status(copy, "repair")
    set_status(copy, rules.COPY_IN_REPAIR)
    job.status = rules.STATUS_SENT
    job.sent_at = now
    job.shipment_id = shipment_id
    job.due_back = rules.due_back_for(now.date(), job.kind, job.provider, job.priority)


def send_job(db: Session, now: datetime.datetime, actor: User, job: RepairJob) -> RepairJob:
    if job.status != rules.STATUS_APPROVED:
        raise invalid_job_status(job, "sending")
    if job.provider == rules.PROVIDER_SUPPLIER:
        raise Conflict(
            "A supplier job is sent in a shipment", code="SHIPMENT_REQUIRED", details={"id": job.id}
        )
    start_repair(db, now, job)
    _emit(db, now, actor, "repair_job_sent", job, due_back=format_optional_date(job.due_back))
    return job


def _apply_return(
    job: RepairJob, now: datetime.datetime, outcome: str, actual_cost: Decimal, cost_note: str, overrun: bool
) -> None:
    job.status = rules.STATUS_RETURNED
    job.returned_at = now
    job.outcome = outcome
    job.actual_cost = actual_cost
    job.cost_note = cost_note
    job.cost_overrun = overrun


def _update_copy_after_return(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    copy: Copy,
    outcome: str,
) -> None:
    if outcome == rules.OUTCOME_REPAIRED:
        copy.condition = rules.CONDITION_GOOD
        release_copy(db, copy, now, holidays, actor.id)
    else:
        set_status(copy, rules.COPY_DAMAGED)


def return_job(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    job: RepairJob,
    *,
    outcome: str,
    actual_cost: Decimal,
    cost_note: str,
) -> RepairJob:
    overrun = actual_cost > job.estimated_cost * rules.OVERRUN_FACTOR
    if overrun and not cost_note:
        percent = int(rules.OVERRUN_FACTOR * 100)
        raise ValidationFailed.single(
            "cost_note", f"cost_note is required when the actual cost is over {percent} % of the estimate"
        )
    if job.status != rules.STATUS_SENT:
        raise invalid_job_status(job, "return")
    copy = db.get_one(Copy, job.copy_id)
    _apply_return(job, now, outcome, actual_cost, cost_note, overrun)
    _emit(
        db,
        now,
        actor,
        "repair_job_returned",
        job,
        outcome=outcome,
        actual_cost=format_amount(actual_cost),
        cost_overrun=overrun,
    )
    _update_copy_after_return(db, now, actor, holidays, copy, outcome)
    return job


def lose_job(db: Session, now: datetime.datetime, actor: User, job: RepairJob) -> RepairJob:
    if job.status != rules.STATUS_SENT:
        raise invalid_job_status(job, "loss")
    copy = db.get_one(Copy, job.copy_id)
    job.status = rules.STATUS_LOST
    set_status(copy, rules.COPY_LOST)
    copy.current_branch_id = None
    _emit(db, now, actor, "repair_job_lost", job, claim_amount=claim_amount(job, copy.price))
    return job


def job_list_stmt(
    today: datetime.date,
    *,
    status: str | None = None,
    branch_id: int | None = None,
    provider: str | None = None,
    supplier_id: int | None = None,
    kind: str | None = None,
    overdue: bool | None = None,
    copy_id: int | None = None,
) -> sa.Select[tuple[RepairJob]]:
    stmt = optional_filters(
        sa.select(RepairJob).order_by(RepairJob.id.desc()),
        (
            (RepairJob.status, status),
            (RepairJob.branch_id, branch_id),
            (RepairJob.provider, provider),
            (RepairJob.supplier_id, supplier_id),
            (RepairJob.kind, kind),
            (RepairJob.copy_id, copy_id),
        ),
    )
    if overdue is not None:
        is_overdue = RepairJob.overdue_clause(today)
        stmt = stmt.where(is_overdue if overdue else sa.not_(is_overdue))
    return stmt


def _mark_overdue(db: Session, now: datetime.datetime, today: datetime.date) -> tuple[list[RepairJob], list[RepairJob]]:
    """Mark the overdue jobs that are not marked yet; return all overdue jobs and the newly marked ones."""
    overdue = list(db.scalars(sa.select(RepairJob).where(RepairJob.overdue_clause(today)).order_by(RepairJob.id)))
    newly = [job for job in overdue if job.overdue_marked_at is None]
    for job in newly:
        job.overdue_marked_at = now
    return overdue, newly


def _expire_requests(db: Session, now: datetime.datetime) -> list[RepairJob]:
    """Cancel the requests that were not approved in time; return them."""
    cutoff = now - datetime.timedelta(days=rules.REQUEST_EXPIRY_DAYS)
    stale = list(
        db.scalars(
            sa.select(RepairJob)
            .where(RepairJob.status == rules.STATUS_REQUESTED, RepairJob.requested_at < cutoff)
            .order_by(RepairJob.id)
        )
    )
    for job in stale:
        job.status = rules.STATUS_CANCELLED
        job.cancel_reason = rules.CANCEL_EXPIRED
    return stale


def process(db: Session, now: datetime.datetime, actor: User) -> ProcessResult:
    """Mark the overdue jobs and cancel the expired requests."""
    overdue, newly = _mark_overdue(db, now, now.date())
    stale = _expire_requests(db, now)
    record(
        db,
        at=now,
        event="preservation_processed",
        actor_user_id=actor.id,
        entity_type="repair_job",
        entity_id=None,
        details={
            "overdue": len(overdue),
            "newly_overdue": len(newly),
            "expired_requests": len(stale),
            "newly_overdue_job_ids": [j.id for j in newly],
            "expired_job_ids": [j.id for j in stale],
        },
    )
    return ProcessResult(len(overdue), len(newly), len(stale))
