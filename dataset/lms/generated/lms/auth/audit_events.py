"""Audit entries about users, shared by the login, account and user-management code."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record


def record_user_event(
    db: Session,
    now: datetime.datetime,
    event: str,
    *,
    user_id: int | None,
    actor_user_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Record ``event`` about the user ``user_id`` (``None`` if the address matched no user)."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="user",
        entity_id=user_id,
        details=details,
    )
