"""Helpers shared inside module 27.

Imports only models, errors and the audit log, so that every file of the module can use it."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.core.errors import Conflict, NotFound
from lms.messaging.models import Thread
from lms.messaging.rules import THREAD_LIMIT

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], ident: int, label: str, resource: str) -> T:
    """The row with the primary key ``ident`` or ``404 NOT_FOUND``."""
    row = db.get(model, ident)
    if row is None:
        raise NotFound(f"{label} {ident} does not exist", details={"resource": resource, "id": ident})
    return row


def audit(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Add an audit entry at ``now``."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def thread_closed_error(thread: Thread) -> Conflict:
    return Conflict("The thread is closed", code="THREAD_CLOSED", details={"id": thread.id})


def thread_not_closed_error(thread: Thread) -> Conflict:
    return Conflict("The thread is not closed", code="THREAD_NOT_CLOSED", details={"status": thread.status})


def thread_limit_error() -> Conflict:
    return Conflict(
        "The member has too many threads that are not closed",
        code="THREAD_LIMIT_REACHED",
        details={"limit": THREAD_LIMIT},
    )
