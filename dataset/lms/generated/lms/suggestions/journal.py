"""Audit entries about a suggestion (the audit entity is always ``suggestion``)."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record


def record_suggestion_event(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    suggestion_id: int | None,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="suggestion",
        entity_id=suggestion_id,
        details=details,
    )
