"""Small helpers shared by the files of the package.

Imports only the audit log (and SQLAlchemy), so that ``usage.py`` can use it without import cycles.
"""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record


def record_event(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_type: str,
    entity_id: int | None,
    details: dict[str, Any],
) -> None:
    """Write one audit entry for ``event`` on an entity."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def count(db: Session, stmt: sa.Select[Any]) -> int:
    """The result of a ``count`` query as an int (``0`` when the database gives no row)."""
    return db.scalar(stmt) or 0


def where_flag(stmt: sa.Select[Any], clause: sa.ColumnElement[bool], value: bool | None) -> sa.Select[Any]:
    """Keep the rows for which ``clause`` holds (``value`` true) or does not hold (false); no filter for ``None``."""
    if value is None:
        return stmt
    return stmt.where(clause if value else sa.not_(clause))
