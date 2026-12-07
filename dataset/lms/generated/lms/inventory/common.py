"""Helpers shared by the files of module 24."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.core.errors import NotFound
from lms.core.timeutil import format_datetime
from lms.inventory.models import InventoryCount

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], id: int, label: str, resource: str) -> T:
    """The row of ``model`` with the id, or ``NotFound`` naming ``label`` and ``resource``."""
    row = db.get(model, id)
    if row is None:
        raise NotFound(f"{label} {id} does not exist", details={"resource": resource, "id": id})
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


def emit_count_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    count: InventoryCount,
    **extra: Any,
) -> None:
    """Record an audit entry of a count with its branch, name and prefix."""
    audit(
        db,
        now,
        actor.id,
        event,
        "inventory_count",
        count.id,
        {"branch_id": count.branch_id, "name": count.name, "shelf_prefix": count.shelf_prefix, **extra},
    )


def format_optional(value: datetime.datetime | None) -> str | None:
    """The API text of a time, or ``None``."""
    return format_datetime(value) if value is not None else None
