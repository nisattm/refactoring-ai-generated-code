"""Helpers shared by the files of module 29.

Imports only the models, the errors and the audit log, so that every other file of the module (including the
cycle-free ``usage``) can use it."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.members.models import Member
from lms.printing.models import JOB_QUEUED, PRINTER_ACTIVE, Printer, PrintJob

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], ident: int, label: str, resource: str) -> T:
    """The row of ``model`` with the id ``ident``, or ``NotFound`` ("<label> <id> does not exist")."""
    obj = db.get(model, ident)
    if obj is None:
        raise NotFound(f"{label} {ident} does not exist", details={"resource": resource, "id": ident})
    return obj


def audit(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Record an audit entry at ``now``."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def require_member_may_print(member: Member, today: datetime.date) -> None:
    """The member is not passive and the membership has not expired."""
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")


def require_printer_available(printer: Printer) -> None:
    """The printer is ``active``."""
    if printer.status != PRINTER_ACTIVE:
        raise Conflict("The printer is not available", code="PRINTER_UNAVAILABLE", details={"status": printer.status})


def require_queued(job: PrintJob) -> None:
    """The job is ``queued``."""
    if job.status != JOB_QUEUED:
        raise Conflict("The print job is not queued", code="PRINT_JOB_NOT_QUEUED", details={"status": job.status})
