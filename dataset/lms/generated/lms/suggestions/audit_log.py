"""Audit entries of module 25.

Imports only the audit log, so that every file of the module can use it without import cycles."""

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
    """An audit entry about a suggestion (``suggestion_id`` is ``None`` for the expiry run)."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="suggestion",
        entity_id=suggestion_id,
        details=details,
    )
