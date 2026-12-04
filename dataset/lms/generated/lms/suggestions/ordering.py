"""Ordering approved suggestions and expiry of old ones."""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import QueryableAttribute, Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import BusinessRuleViolation, Conflict, reference_not_found
from lms.notifications.service import notify_suggestion
from lms.purchasing import service as purchasing
from lms.purchasing.models import PurchaseOrder, Supplier
from lms.purchasing.schemas import LineIn
from lms.suggestions import rules
from lms.suggestions.checks import check_branch_active, invalid_status
from lms.suggestions.common import approval_of, record_event
from lms.suggestions.models import Suggestion
from lms.suggestions.schemas import SuggestionProcessOut


def _load_inputs(
    db: Session, supplier_id: int, branch_id: int, suggestion_ids: list[int]
) -> tuple[Branch, Supplier, list[Suggestion]]:
    """The branch, the supplier and the suggestions (in the order asked for); the first unknown one is a ``422``."""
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
    return branch, supplier, [found[i] for i in suggestion_ids]


def _require_orderable(branch: Branch, supplier: Supplier, suggestions: list[Suggestion], branch_id: int) -> None:
    """The ``409`` checks, in the order that decides which error is returned: the branch is checked before all
    others, then the supplier, the status of each suggestion and its branch."""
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
    """One line for each book: the sum of the quantities at the highest estimated price."""
    quantities: dict[int, int] = defaultdict(int)
    prices: dict[int, Decimal] = {}
    for suggestion in suggestions:
        approval = approval_of(suggestion)
        quantities[approval.book_id] += approval.quantity
        prices[approval.book_id] = max(
            prices.get(approval.book_id, approval.estimated_price), approval.estimated_price
        )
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
    *,
    supplier_id: int,
    branch_id: int,
) -> None:
    for suggestion in suggestions:
        suggestion.status = rules.ORDERED
        suggestion.ordered_at = now
        suggestion.purchase_order_id = purchase_order.id
    db.flush()
    record_event(
        db,
        now,
        actor.id,
        "suggestions_ordered",
        purchase_order.id,
        {"supplier_id": supplier_id, "branch_id": branch_id, "suggestion_ids": [s.id for s in suggestions]},
        entity_type="purchase_order",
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
    """Order approved suggestions from a supplier in one purchase order: all or nothing."""
    branch, supplier, suggestions = _load_inputs(db, supplier_id, branch_id, suggestion_ids)
    _require_orderable(branch, supplier, suggestions, branch_id)
    lines = _order_lines(suggestions)
    purchase_order = purchasing.create_order(
        db, now, actor, supplier_id=supplier_id, branch_id=branch_id, lines=lines
    )
    by_id = sorted(suggestions, key=lambda s: s.id)
    _mark_ordered(db, now, actor, purchase_order, by_id, supplier_id=supplier_id, branch_id=branch_id)
    for suggestion in by_id:
        _notify_ordered(db, now, suggestion)
    return purchase_order


def _expired(
    db: Session,
    status: str,
    date_column: QueryableAttribute[Any],
    days: int,
    now: datetime.datetime,
) -> list[Suggestion]:
    """The suggestions with the status whose date is more than ``days`` days old, by id."""
    stmt = (
        sa.select(Suggestion)
        .where(Suggestion.status == status, date_column < now - datetime.timedelta(days=days))
        .order_by(Suggestion.id)
    )
    return list(db.scalars(stmt))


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
    """Expire the submitted suggestions and the approved ones that waited too long."""
    submitted = _expired(db, rules.SUBMITTED, Suggestion.submitted_at, rules.SUBMITTED_EXPIRY_DAYS, now)
    approved = _expired(db, rules.APPROVED, Suggestion.reviewed_at, rules.APPROVED_EXPIRY_DAYS, now)
    for suggestion in [*submitted, *approved]:
        suggestion.status = rules.EXPIRED
        _notify_expired(db, now, suggestion)
    result = SuggestionProcessOut(expired_submitted=len(submitted), expired_approved=len(approved))
    record_event(
        db,
        now,
        actor.id,
        "suggestions_processed",
        None,
        result.model_dump() | {"suggestion_ids": [s.id for s in [*submitted, *approved]]},
    )
    return result
