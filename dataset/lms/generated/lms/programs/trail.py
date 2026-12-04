"""Audit log entries written by module 26 (one helper per entity type)."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record


def _record(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def program_event(
    db: Session, now: datetime.datetime, actor_user_id: int | None, event: str, program_id: int | None, **details: Any
) -> None:
    _record(db, now, actor_user_id, event, "program", program_id, details)


def participation_event(
    db: Session, now: datetime.datetime, actor_user_id: int | None, event: str, participation_id: int, **details: Any
) -> None:
    _record(db, now, actor_user_id, event, "program_participation", participation_id, details)


def entry_event(
    db: Session, now: datetime.datetime, actor_user_id: int | None, event: str, entry_id: int, **details: Any
) -> None:
    _record(db, now, actor_user_id, event, "program_entry", entry_id, details)
