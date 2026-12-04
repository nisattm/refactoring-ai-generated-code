"""Ordering approved suggestions and expiry of old ones."""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import InstrumentedAttribute, Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import BusinessRuleViolation, Conflict, reference_not_found
from lms.purchasing import service as purchasing
from lms.purchasing.models import PurchaseOrder, Supplier
from lms.purchasing.schemas import LineIn
from lms.suggestions import rules
from lms.suggestions.checks import check_branch_active, invalid_status
from lms.suggestions.common import notify_owner
from lms.suggestions.models import Suggestion
from lms.suggestions.schemas import SuggestionProcessOut

# --- order ----------------------------------------------------------------------------------


def _load_inputs(
    db: Session, supplier_id: int, branch_id: int, suggestion_ids: list[int]
) -> tuple[Supplier, Branch, list[Suggestion]]:
    """The supplier, the branch and the suggestions (in the requested order); a missing one is a ``422``, checked in
    this order."""
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise reference_not_found("supplier_id", supplier_id)
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    found = {s.id: s for s in db.scalars(sa.select(Suggestion).where(Suggestion.id.in_(suggestion_ids)))}
    for suggestion_id in suggestion_ids:
        if suggestion_id not in found:
            raise reference_not_found("suggestion_ids", suggestion_id)
    return supplier, branch, [found[i] for i in suggestion_ids]


def _require_orderable(branch: Branch, supplier: Supplier, suggestions: list[Suggestion], branch_id: int) -> None:
    """The branch (checked before all other ``409`` checks) and the supplier are active, every suggestion is approved
    (checked for all suggestions first) and belongs to the branch."""
    check_branch_active(branch)
    if not supplier.is_active:
        raise Conflict("The supplier is inactive", code="SUPPLIER_INACTIVE", details={"id": supplier.id})
    for suggestion in suggestions:
        if not suggestion.is_approved:
            raise invalid_status(suggestion, "order", extra={"suggestion_id": suggestion.id})
    for suggestion in suggestions:
        if suggestion.branch_id != branch_id:
            raise Conflict(
                f"Suggestion {suggestion.id} is for another branch",
                code="SUGGESTION_BRANCH_MISMATCH",
                details={"suggestion_id": suggestion.id},
            )


def _order_lines(suggestions: list[Suggestion]) -> list[LineIn]:
    """One line for each book: the sum of the quantities and the highest estimated price."""
    quantities: dict[int, int] = defaultdict(int)
    prices: dict[int, Decimal] = {}
    for suggestion in suggestions:
        book_id, quantity, price = suggestion.approval()
        quantities[book_id] += quantity
        prices[book_id] = max(prices.get(book_id, price), price)
    for book_id, quantity in quantities.items():
        if quantity > rules.MAX_LINE_QUANTITY:
            raise BusinessRuleViolation(
                f"The suggestions of a book add up to more than {rules.MAX_LINE_QUANTITY} copies",
                details={"book_id": book_id, "quantity": quantity},
            )
    return [LineIn(book_id=b, quantity=quantities[b], unit_price=prices[b]) for b in sorted(quantities)]


def _mark_ordered(
    db: Session,
    now: datetime.datetime,
    actor: User,
    suggestions: list[Suggestion],
    purchase_order: PurchaseOrder,
    *,
    supplier_id: int,
    branch_id: int,
) -> None:
    for suggestion in suggestions:
        suggestion.status = rules.ORDERED
        suggestion.ordered_at = now
        suggestion.purchase_order_id = purchase_order.id
    db.flush()
    record(
        db,
        at=now,
        event="suggestions_ordered",
        actor_user_id=actor.id,
        entity_type="purchase_order",
        entity_id=purchase_order.id,
        details={"supplier_id": supplier_id, "branch_id": branch_id, "suggestion_ids": [s.id for s in suggestions]},
    )


def _notify_ordered(db: Session, now: datetime.datetime, suggestions: list[Suggestion]) -> None:
    for suggestion in suggestions:
        notify_owner(
            db, now, suggestion, "suggestion_ordered", f'The library ordered "{suggestion.title}", which you suggested.'
        )


def order(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    supplier_id: int,
    branch_id: int,
    suggestion_ids: list[int],
) -> PurchaseOrder:
    """All or nothing."""
    supplier, branch, suggestions = _load_inputs(db, supplier_id, branch_id, suggestion_ids)
    _require_orderable(branch, supplier, suggestions, branch_id)
    lines = _order_lines(suggestions)
    purchase_order = purchasing.create_order(
        db, now, actor, supplier_id=supplier_id, branch_id=branch_id, lines=lines
    )
    by_id = sorted(suggestions, key=lambda s: s.id)
    _mark_ordered(db, now, actor, by_id, purchase_order, supplier_id=supplier_id, branch_id=branch_id)
    _notify_ordered(db, now, by_id)
    return purchase_order


# --- expiry ---------------------------------------------------------------------------------


def _expired(
    db: Session,
    now: datetime.datetime,
    status: str,
    date_column: InstrumentedAttribute[Any],
    days: int,
) -> list[Suggestion]:
    """The suggestions with the status whose ``date_column`` is more than ``days`` days ago, by id."""
    stmt = sa.select(Suggestion).where(Suggestion.status == status, date_column < now - datetime.timedelta(days=days))
    return list(db.scalars(stmt.order_by(Suggestion.id)))


def _expire(db: Session, now: datetime.datetime, suggestion: Suggestion) -> None:
    suggestion.status = rules.EXPIRED
    notify_owner(db, now, suggestion, "suggestion_expired", f'Your suggestion "{suggestion.title}" expired.')


def process(db: Session, now: datetime.datetime, actor: User) -> SuggestionProcessOut:
    """Expire the submitted and approved suggestions that waited too long."""
    submitted = _expired(db, now, rules.SUBMITTED, Suggestion.submitted_at, rules.SUBMITTED_EXPIRY_DAYS)
    approved = _expired(db, now, rules.APPROVED, Suggestion.reviewed_at, rules.APPROVED_EXPIRY_DAYS)
    for suggestion in [*submitted, *approved]:
        _expire(db, now, suggestion)
    result = SuggestionProcessOut(expired_submitted=len(submitted), expired_approved=len(approved))
    record(
        db,
        at=now,
        event="suggestions_processed",
        actor_user_id=actor.id,
        entity_type="suggestion",
        entity_id=None,
        details=result.model_dump() | {"suggestion_ids": [s.id for s in [*submitted, *approved]]},
    )
    return result
