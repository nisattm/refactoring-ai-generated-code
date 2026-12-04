"""Small helpers shared by the files of the suggestions package: errors, audit events, formatting, filters."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import InstrumentedAttribute

from lms.audit.service import changes, record
from lms.core.errors import NotFound
from lms.core.timeutil import format_datetime

_Stmt = TypeVar("_Stmt", bound=sa.Select[Any])


def not_found(message: str, resource: str, **ids: int) -> NotFound:
    """A ``404`` for an addressed resource; ``ids`` name the missing thing in the details."""
    return NotFound(message, details={"resource": resource, **ids})


def resource_not_found(resource: str, resource_id: int) -> NotFound:
    """A ``404`` for a resource addressed by its id, for example ``Suggestion 7 does not exist``."""
    return not_found(f"{resource.capitalize()} {resource_id} does not exist", resource, id=resource_id)


def format_optional_datetime(value: datetime.datetime | None) -> str | None:
    return None if value is None else format_datetime(value)


def where_equals(stmt: _Stmt, column: InstrumentedAttribute[Any], value: Any) -> _Stmt:
    """Filter ``column == value`` unless ``value`` is ``None`` (the filter was not given)."""
    return stmt if value is None else stmt.where(column == value)


def record_suggestion_event(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    suggestion_id: int | None,
    details: dict[str, Any],
) -> None:
    """Write the audit entry of an event on a suggestion."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type="suggestion",
        entity_id=suggestion_id,
        details=details,
    )


def apply_fields(target: Any, fields: dict[str, Any]) -> dict[str, Any]:
    """Set ``fields`` on ``target`` and return the audit diff of the values that really changed."""
    diff = changes({name: getattr(target, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(target, name, value)
    return diff
