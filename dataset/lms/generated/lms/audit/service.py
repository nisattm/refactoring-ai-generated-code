"""Recording audit entries (LIB-AUD-01, LIB-AUD-02)."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.models import AuditEntry
from lms.core.clock import LOCAL_TZ

# Events and entity type recorded by the import and the export (LIB-IO-01, LIB-IO-09).
EVENT_DATA_IMPORTED = "data_imported"
EVENT_DATA_EXPORTED = "data_exported"
ENTITY_DATASET = "dataset"

FieldChanges = dict[str, dict[str, Any]]


def record(
    session: Session,
    *,
    at: datetime.datetime,
    event: str,
    entity_type: str,
    entity_id: int | None,
    actor_user_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEntry:
    """Add an audit entry to the caller's transaction. ``details`` must not contain secrets."""
    entry = AuditEntry(
        at=at,
        actor_user_id=actor_user_id,
        event=event,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details or {},
    )
    session.add(entry)
    return entry


def changes(old: dict[str, Any], new: dict[str, Any]) -> FieldChanges:
    """``{"field": {"old": ..., "new": ...}}`` for the fields whose value differs (LIB-AUD-02)."""
    return {k: {"old": old[k], "new": new[k]} for k in new if old.get(k) != new[k]}


def _local_day_start(day: datetime.date) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time.min, LOCAL_TZ)


def audit_list_stmt(
    *,
    event: str | None = None,
    actor_user_id: int | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
) -> sa.Select[tuple[AuditEntry]]:
    """LIB-AUD-03: newest first; ``date_from`` and ``date_to`` are inclusive local dates of ``at``."""
    stmt = sa.select(AuditEntry).order_by(AuditEntry.id.desc())
    equal_filters = (
        (AuditEntry.event, event),
        (AuditEntry.actor_user_id, actor_user_id),
        (AuditEntry.entity_type, entity_type),
        (AuditEntry.entity_id, entity_id),
    )
    for column, value in equal_filters:
        if value is not None:
            stmt = stmt.where(column == value)
    if date_from is not None:
        stmt = stmt.where(AuditEntry.at >= _local_day_start(date_from))
    # The exclusive end is the start of the next day. The last representable date has no next day
    # (``date + 1 day`` would overflow), and nothing can be later than it, so no upper bound is needed.
    if date_to is not None and date_to < datetime.date.max:
        stmt = stmt.where(AuditEntry.at < _local_day_start(date_to + datetime.timedelta(days=1)))
    return stmt
