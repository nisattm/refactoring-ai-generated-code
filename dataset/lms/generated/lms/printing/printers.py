"""Printers: create, change, refill (LIB-PRT-01 to LIB-PRT-06, LIB-PRT-33)."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.service import require_active_branch
from lms.core.errors import Conflict
from lms.notifications.service import notify_printing
from lms.printing import common
from lms.printing.models import JOB_QUEUED, PRINTER_ACTIVE, PRINTER_RETIRED, Printer, PrintJob
from lms.printing.rules import LOW_PAPER, MAX_PAPER
from lms.printing.usage import cancel_job


def get_printer_or_404(db: Session, printer_id: int) -> Printer:
    return common.get_or_404(db, Printer, printer_id, "Printer", "printer")


def printer_list_stmt(
    *, branch_id: int | None, status: str | None, color: bool | None, low_paper: bool | None
) -> sa.Select[tuple[Printer]]:
    """LIB-PRT-02, LIB-PRT-33: ordered by ``code``."""
    conditions: list[sa.ColumnElement[bool]] = []
    if branch_id is not None:
        conditions.append(Printer.branch_id == branch_id)
    if status is not None:
        conditions.append(Printer.status == status)
    if color is not None:
        conditions.append(Printer.color == color)
    if low_paper is not None:
        conditions.append(Printer.paper_left < LOW_PAPER if low_paper else Printer.paper_left >= LOW_PAPER)
    return sa.select(Printer).order_by(Printer.code, Printer.id).where(*conditions)


def create_printer(
    db: Session, now: datetime.datetime, actor: User, *, branch_id: int, code: str, name: str, color: bool, duplex: bool
) -> Printer:
    """LIB-PRT-01."""
    require_active_branch(db, "branch_id", branch_id)
    if db.scalar(sa.select(Printer.id).where(Printer.code == code)) is not None:
        raise Conflict("A printer with this code already exists", details={"field": "code"})
    printer = Printer(
        branch_id=branch_id, code=code, name=name, color=color, duplex=duplex, paper_left=0, status=PRINTER_ACTIVE
    )
    db.add(printer)
    db.flush()
    common.audit(
        db,
        now,
        actor.id,
        "printer_created",
        "printer",
        printer.id,
        {"branch_id": branch_id, "code": code, "name": name, "color": color, "duplex": duplex},
    )
    return printer


def _snapshot(printer: Printer) -> dict[str, Any]:
    return {"name": printer.name, "color": printer.color, "duplex": printer.duplex, "status": printer.status}


def _cancel_reason(printer: Printer, job: PrintJob) -> str | None:
    if printer.status != PRINTER_ACTIVE:
        return f"printer {printer.code} is {printer.status.replace('_', ' ')}"
    if job.color and not printer.color:
        return f"printer {printer.code} cannot print in color"
    if job.duplex and not printer.duplex:
        return f"printer {printer.code} cannot print on both sides"
    return None


def _require_not_retired(printer: Printer) -> None:
    if printer.status == PRINTER_RETIRED:
        raise Conflict("The printer is retired", code="PRINTER_RETIRED")


def _apply_fields(db: Session, now: datetime.datetime, actor: User, printer: Printer, fields: dict[str, Any]) -> None:
    """Set the fields and record ``printer_changed`` when something changed."""
    old = _snapshot(printer)
    for name, value in fields.items():
        setattr(printer, name, value)
    diff = changes(old, _snapshot(printer))
    if diff:
        common.audit(db, now, actor.id, "printer_changed", "printer", printer.id, diff)


def _cancel_unusable_jobs(db: Session, now: datetime.datetime, actor: User, printer: Printer) -> None:
    """Cancel the queued jobs the printer can no longer print and notify their members."""
    stmt = (
        sa.select(PrintJob)
        .where(PrintJob.printer_id == printer.id, PrintJob.status == JOB_QUEUED)
        .order_by(PrintJob.id)
    )
    queued = db.scalars(stmt)
    for job in list(queued):
        reason = _cancel_reason(printer, job)
        if reason is None:
            continue
        cancel_job(db, now, actor.id, job, reason)
        notify_printing(
            db,
            now,
            job.member_id,
            "print_job_cancelled",
            f'Your print job "{job.title}" was cancelled: {reason}.',
            print_job_id=job.id,
        )


def update_printer(
    db: Session, now: datetime.datetime, actor: User, printer: Printer, fields: dict[str, Any]
) -> Printer:
    """LIB-PRT-03, LIB-PRT-04."""
    if fields:
        _require_not_retired(printer)
    _apply_fields(db, now, actor, printer, fields)
    _cancel_unusable_jobs(db, now, actor, printer)
    return printer


def refill(db: Session, now: datetime.datetime, actor: User, printer: Printer, sheets: int) -> Printer:
    """LIB-PRT-05."""
    _require_not_retired(printer)
    if printer.paper_left + sheets > MAX_PAPER:
        raise Conflict(
            "The printer cannot hold that much paper",
            code="PAPER_CAPACITY_EXCEEDED",
            details={"paper_left": printer.paper_left},
        )
    printer.paper_left += sheets
    common.audit(
        db,
        now,
        actor.id,
        "printer_refilled",
        "printer",
        printer.id,
        {"sheets": sheets, "paper_left": printer.paper_left},
    )
    return printer
