"""Helpers shared by the service modules of printing (``jobs``, ``packs`` and ``printers``)."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.members.models import Member
from lms.notifications.service import notify_printing
from lms.printing.models import PrintJob

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], entity_id: int, *, resource: str, label: str) -> T:
    """The row of ``model`` with the id, or ``NotFound`` that names it ``label`` (text) and ``resource`` (details)."""
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return entity


def check_member_can_use(member: Member, today: datetime.date) -> None:
    """The member must not be passive (checked first) and the membership must not have expired."""
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")


def record_event(
    db: Session,
    now: datetime.datetime,
    actor_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Add an audit entry for ``event`` to the transaction."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def notify_job(db: Session, now: datetime.datetime, job: PrintJob, type_: str, message: str) -> None:
    """Notify the member of ``job`` about the job."""
    notify_printing(db, now, job.member_id, type_, message, print_job_id=job.id)
