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
from lms.notifications.service import notify_suggestion
from lms.purchasing import service as purchasing
from lms.purchasing.models import PurchaseOrder, Supplier
from lms.purchasing.schemas import LineIn
from lms.suggestions import rules
from lms.suggestions.checks import check_branch_active, invalid_status
from lms.suggestions.common import record_suggestion_event
from lms.suggestions.models import Suggestion
from lms.suggestions.schemas import SuggestionProcessOut

# --- order --------------------------------------------------------------------------------------


def _load_inputs(
    db: Session, supplier_id: int, branch_id: int, suggestion_ids: list[int]
) -> tuple[Supplier, Branch, list[Suggestion]]:
    """The supplier, the branch and the suggestions (in the order of ``suggestion_ids``) of an order request.
    A missing one is a ``404``; the supplier is checked first, then the branch, then the suggestions."""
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
    """The ``409`` checks, in this order: branch active (before all other ``409`` checks), supplier active, every
    suggestion approved, every suggestion for the branch."""
    check_branch_active(branch)
    if not supplier.is_active:
        raise Conflict("The supplier is inactive", code="SUPPLIER_INACTIVE", details={"id": supplier.id})
    for suggestion in suggestions:
        if suggestion.status != rules.APPROVED:
            raise invalid_status(suggestion, "order", extra={"suggestion_id": suggestion.id})
    for suggestion in suggestions:
        if suggestion.branch_id != branch_id:
            raise Conflict(
                f"Suggestion {suggestion.id} is for another branch",
                code="SUGGESTION_BRANCH_MISMATCH",
                details={"suggestion_id": suggestion.id},
            )


def _approval_of(suggestion: Suggestion) -> tuple[int, int, Decimal]:
    """Book, quantity and estimated price of an approved suggestion (an approval always sets all three)."""
    book_id, quantity, price = suggestion.book_id, suggestion.quantity, suggestion.estimated_price
    if book_id is None or quantity is None or price is None:
        raise invalid_status(suggestion, "order", extra={"suggestion_id": suggestion.id})
    return book_id, quantity, price


def _order_lines(suggestions: list[Suggestion]) -> list[LineIn]:
    """One line for each book: the quantities add up and the highest estimated price is used."""
    quantities: dict[int, int] = defaultdict(int)
    prices: dict[int, Decimal] = {}
    for suggestion in suggestions:
        book_id, quantity, price = _approval_of(suggestion)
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
    purchase_order: PurchaseOrder,
    suggestions: list[Suggestion],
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


def _notify_ordered(db: Session, now: datetime.datetime, suggestion: Suggestion) -> None:
    notify_suggestion(
        db,
        now,
        suggestion.member_id,
        "suggestion_ordered",
        f'The library ordered "{suggestion.title}", which you suggested.',
        suggestion_id=suggestion.id,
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
    """Order approved suggestions from a supplier: all or nothing."""
    supplier, branch, suggestions = _load_inputs(db, supplier_id, branch_id, suggestion_ids)
    _require_orderable(branch, supplier, suggestions, branch_id)
    lines = _order_lines(suggestions)
    purchase_order = purchasing.create_order(db, now, actor, supplier_id=supplier_id, branch_id=branch_id, lines=lines)
    by_id = sorted(suggestions, key=lambda s: s.id)
    _mark_ordered(db, now, actor, purchase_order, by_id, supplier_id, branch_id)
    for suggestion in by_id:
        _notify_ordered(db, now, suggestion)
    return purchase_order


# --- expiry -------------------------------------------------------------------------------------


def _expired(
    db: Session, status: str, date_column: InstrumentedAttribute[Any], cutoff: datetime.datetime
) -> list[Suggestion]:
    """The suggestions with ``status`` whose ``date_column`` lies before ``cutoff``, by id."""
    stmt = sa.select(Suggestion).where(Suggestion.status == status, date_column < cutoff)
    return list(db.scalars(stmt.order_by(Suggestion.id)))


def _notify_expired(db: Session, now: datetime.datetime, suggestion: Suggestion) -> None:
    notify_suggestion(
        db,
        now,
        suggestion.member_id,
        "suggestion_expired",
        f'Your suggestion "{suggestion.title}" expired.',
        suggestion_id=suggestion.id,
    )


def process(db: Session, now: datetime.datetime, actor: User) -> SuggestionProcessOut:
    """Expire the submitted and the approved suggestions that waited too long."""
    submitted = _expired(
        db,
        rules.SUBMITTED,
        Suggestion.submitted_at,
        now - datetime.timedelta(days=rules.SUBMITTED_EXPIRY_DAYS),
    )
    approved = _expired(
        db,
        rules.APPROVED,
        Suggestion.reviewed_at,
        now - datetime.timedelta(days=rules.APPROVED_EXPIRY_DAYS),
    )
    for suggestion in [*submitted, *approved]:
        suggestion.status = rules.EXPIRED
        _notify_expired(db, now, suggestion)
    result = SuggestionProcessOut(expired_submitted=len(submitted), expired_approved=len(approved))
    record_suggestion_event(
        db,
        now,
        actor.id,
        "suggestions_processed",
        None,
        result.model_dump() | {"suggestion_ids": [s.id for s in [*submitted, *approved]]},
    )
    return result
