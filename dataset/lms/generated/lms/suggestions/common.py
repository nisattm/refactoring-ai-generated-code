"""Small helpers shared by the files of the package: not-found errors, audit events, optional formatting and
filtering, and the figures of an approval."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any, NamedTuple, TypeVar

import sqlalchemy as sa
from sqlalchemy.orm import QueryableAttribute, Session

from lms.audit.service import record
from lms.core.errors import NotFound
from lms.core.timeutil import format_datetime
from lms.suggestions.models import Suggestion

_Row = TypeVar("_Row", bound=tuple[Any, ...])


def not_found(message: str, resource: str, **ids: int) -> NotFound:
    """A ``404`` for a resource of the URL; ``ids`` identify it in the details."""
    return NotFound(message, details={"resource": resource, **ids})


def suggestion_not_found(suggestion_id: int) -> NotFound:
    return not_found(f"Suggestion {suggestion_id} does not exist", "suggestion", id=suggestion_id)


def get_suggestion_or_404(db: Session, suggestion_id: int) -> Suggestion:
    suggestion = db.get(Suggestion, suggestion_id)
    if suggestion is None:
        raise suggestion_not_found(suggestion_id)
    return suggestion


def record_event(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    event: str,
    entity_id: int | None,
    details: dict[str, Any],
    *,
    entity_type: str = "suggestion",
) -> None:
    """Write an audit event about a suggestion (or, with ``entity_type``, about another entity)."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def format_optional_datetime(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value is not None else None


def filter_equal(stmt: sa.Select[_Row], column: QueryableAttribute[Any], value: Any | None) -> sa.Select[_Row]:
    """Restrict ``stmt`` to rows where ``column`` equals ``value``; no restriction when ``value`` is ``None``."""
    return stmt if value is None else stmt.where(column == value)


class Approval(NamedTuple):
    """What an approved suggestion asks for."""

    book_id: int
    quantity: int
    estimated_price: Decimal


def approval_of(suggestion: Suggestion) -> Approval:
    """The book, quantity and price of an approved suggestion; approval always sets all three."""
    if suggestion.book_id is None or suggestion.quantity is None or suggestion.estimated_price is None:
        raise RuntimeError(f"Suggestion {suggestion.id} has no complete approval")
    return Approval(suggestion.book_id, suggestion.quantity, suggestion.estimated_price)
