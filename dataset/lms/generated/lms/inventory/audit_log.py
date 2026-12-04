"""Audit entries written by module 24."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.inventory.models import InventoryCount


def emit_count_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    count: InventoryCount,
    **extra: Any,
) -> None:
    """Record an event of a count; the details always carry the branch, name and shelf prefix of the count."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="inventory_count",
        entity_id=count.id,
        details={"branch_id": count.branch_id, "name": count.name, "shelf_prefix": count.shelf_prefix, **extra},
    )
