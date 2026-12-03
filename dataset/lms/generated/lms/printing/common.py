"""Helpers shared by the service files of printing: lookups, the member check, audit records and notifications."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.members.models import Member
from lms.notifications.service import notify_printing
from lms.printing.models import PrintJob

_Row = TypeVar("_Row")


def get_or_404(db: Session, model: type[_Row], entity_id: int, *, resource: str, label: str) -> _Row:
    """The row of ``model`` with the id, or a 404 that names it as ``label`` and ``resource``."""
    row = db.get(model, entity_id)
    if row is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return row


def require_row(db: Session, model: type[_Row], entity_id: int) -> _Row:
    """The row of ``model`` that another row refers to; a missing row is a broken reference, not a client error."""
    row = db.get(model, entity_id)
    if row is None:
        raise LookupError(f"{model.__name__} {entity_id} is referenced but does not exist")
    return row


def check_member_can_use(member: Member, today: datetime.date) -> None:
    """The member must not be passive and the membership must not have expired."""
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
    """Write an audit record."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def notify_job(db: Session, now: datetime.datetime, job: PrintJob, event: str, message: str) -> None:
    """Notify the member of the job about the job."""
    notify_printing(db, now, job.member_id, event, message, print_job_id=job.id)
