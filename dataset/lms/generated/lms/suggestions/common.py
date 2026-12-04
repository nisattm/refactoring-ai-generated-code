"""Small helpers shared by the files of the suggestions package: not-found errors, optional filters and formats,
and the audit and notification calls that are the same everywhere."""

from __future__ import annotations

import datetime
from typing import Any, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import InstrumentedAttribute, Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.core.errors import NotFound
from lms.core.timeutil import format_datetime
from lms.notifications.service import notify_suggestion
from lms.suggestions.models import Suggestion

_RowT = TypeVar("_RowT", bound=tuple[Any, ...])


def not_found(resource: str, message: str, **ids: int) -> NotFound:
    """A ``404`` that names the missing resource and the ids that were looked up."""
    return NotFound(message, details={"resource": resource, **ids})


def suggestion_not_found(suggestion_id: int) -> NotFound:
    return not_found("suggestion", f"Suggestion {suggestion_id} does not exist", id=suggestion_id)


def format_optional_datetime(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def filter_equal(
    stmt: sa.Select[_RowT], column: InstrumentedAttribute[Any], value: object | None
) -> sa.Select[_RowT]:
    """Restrict ``column`` to ``value`` when a value was given."""
    return stmt if value is None else stmt.where(column == value)


def apply_fields(entity: object, fields: dict[str, Any]) -> dict[str, Any]:
    """Set the fields on the entity and return what changed (as the audit log shows it)."""
    diff = changes({name: getattr(entity, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(entity, name, value)
    return diff


def suggestion_event(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    suggestion: Suggestion,
    details: dict[str, Any],
) -> None:
    """Audit entry about one suggestion."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="suggestion",
        entity_id=suggestion.id,
        details=details,
    )


def notify_owner(db: Session, now: datetime.datetime, suggestion: Suggestion, kind: str, text: str) -> None:
    """Notify the member who made the suggestion."""
    notify_suggestion(db, now, suggestion.member_id, kind, text, suggestion_id=suggestion.id)
