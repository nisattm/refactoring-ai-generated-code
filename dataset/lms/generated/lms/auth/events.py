"""Audit entries about users (LIB-AUD-01)."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.audit.service import record


def record_user_event(
    db: Session,
    now: datetime.datetime,
    event: str,
    user_id: int | None,
    *,
    actor_id: int | None = None,
    details: dict[str, object] | None = None,
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_id,
        entity_type="user",
        entity_id=user_id,
        details=details,
    )
