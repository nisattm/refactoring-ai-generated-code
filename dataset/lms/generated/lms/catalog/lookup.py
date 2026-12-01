"""Shared helpers of the catalog services: 404 errors and audit entries."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.core.errors import NotFound


def not_found(resource: str, resource_id: int) -> NotFound:
    return NotFound(
        f"{resource.capitalize()} {resource_id} does not exist", details={"resource": resource, "id": resource_id}
    )


def audit(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    entity_type: str,
    entity_id: int,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )
