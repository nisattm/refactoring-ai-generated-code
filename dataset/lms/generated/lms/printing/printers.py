"""Printers: create, list, change, refill."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.branches.service import require_active_branch
from lms.core.errors import Conflict
from lms.printing.common import get_or_404, notify_job_owner, record_event
from lms.printing.models import PRINTER_ACTIVE, PRINTER_RETIRED, Printer, PrintJob
from lms.printing.rules import MAX_PAPER
from lms.printing.usage import cancel_job, queued_jobs_stmt


def get_printer_or_404(db: Session, printer_id: int) -> Printer:
    return get_or_404(db, Printer, printer_id, "printer")


def _flag_filter(clause: sa.ColumnElement[bool], flag: bool) -> sa.ColumnElement[bool]:
    """``clause`` when ``flag`` is true, else its opposite."""
    return clause if flag else ~clause


def printer_list_stmt(
    *, branch_id: int | None, status: str | None, color: bool | None, low_paper: bool | None
) -> sa.Select[tuple[Printer]]:
    """Ordered by ``code``; each filter that is given narrows the list."""
    stmt = sa.select(Printer).order_by(Printer.code, Printer.id)
    if branch_id is not None:
        stmt = stmt.where(Printer.branch_id == branch_id)
    if status is not None:
        stmt = stmt.where(Printer.status == status)
    if color is not None:
        stmt = stmt.where(Printer.color == color)
    if low_paper is not None:
        stmt = stmt.where(_flag_filter(Printer.low_paper_clause(), low_paper))
    return stmt


def create_printer(
    db: Session, now: datetime.datetime, actor: User, *, branch_id: int, code: str, name: str, color: bool, duplex: bool
) -> Printer:
    """Create an active printer without paper in an active branch; the code must be new."""
    require_active_branch(db, "branch_id", branch_id)
    if db.scalar(sa.select(Printer.id).where(Printer.code == code)) is not None:
        raise Conflict("A printer with this code already exists", details={"field": "code"})
    printer = Printer(
        branch_id=branch_id, code=code, name=name, color=color, duplex=duplex, paper_left=0, status=PRINTER_ACTIVE
    )
    db.add(printer)
    db.flush()
    record_event(
        db,
        now,
        actor.id,
        "printer_created",
        "printer",
        printer.id,
        {"branch_id": branch_id, "code": code, "name": name, "color": color, "duplex": duplex},
    )
    return printer


def _retired_error() -> Conflict:
    return Conflict("The printer is retired", code="PRINTER_RETIRED")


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


def _apply_fields(printer: Printer, fields: dict[str, Any]) -> dict[str, Any]:
    """Set the fields on the printer; return what changed (empty when nothing did)."""
    old = _snapshot(printer)
    for name, value in fields.items():
        setattr(printer, name, value)
    return changes(old, _snapshot(printer))


def _cancel_queued_jobs(db: Session, now: datetime.datetime, actor: User, printer: Printer) -> None:
    """Cancel the queued jobs the printer can no longer print, and tell their members why."""
    queued = db.scalars(queued_jobs_stmt(printer_id=printer.id).order_by(PrintJob.id))
    for job in list(queued):
        reason = _cancel_reason(printer, job)
        if reason is None:
            continue
        cancel_job(db, now, actor.id, job, reason)
        notify_job_owner(
            db, now, job, "print_job_cancelled", f'Your print job "{job.title}" was cancelled: {reason}.'
        )


def update_printer(
    db: Session, now: datetime.datetime, actor: User, printer: Printer, fields: dict[str, Any]
) -> Printer:
    """Change the fields of a printer that is not retired, then cancel the queued jobs it can no longer print."""
    if printer.status == PRINTER_RETIRED and fields:
        raise _retired_error()
    diff = _apply_fields(printer, fields)
    if diff:
        record_event(db, now, actor.id, "printer_changed", "printer", printer.id, diff)
    _cancel_queued_jobs(db, now, actor, printer)
    return printer


def refill(db: Session, now: datetime.datetime, actor: User, printer: Printer, sheets: int) -> Printer:
    """Add paper to a printer that is not retired, up to its capacity."""
    if printer.status == PRINTER_RETIRED:
        raise _retired_error()
    if printer.paper_left + sheets > MAX_PAPER:
        raise Conflict(
            "The printer cannot hold that much paper",
            code="PAPER_CAPACITY_EXCEEDED",
            details={"paper_left": printer.paper_left},
        )
    printer.paper_left += sheets
    record_event(
        db,
        now,
        actor.id,
        "printer_refilled",
        "printer",
        printer.id,
        {"sheets": sheets, "paper_left": printer.paper_left},
    )
    return printer
