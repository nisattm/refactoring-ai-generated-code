"""Ordering approved suggestions and expiry of old ones (LIB-SUG-26 to LIB-SUG-28, LIB-SUG-34, LIB-SUG-35)."""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal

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
from lms.suggestions.common import audit_suggestion
from lms.suggestions.models import APPROVED, EXPIRED, ORDERED, SUBMITTED, Suggestion
from lms.suggestions.schemas import ProcessOut
from lms.suggestions.service import check_branch_active, invalid_status


def _load_suggestions(db: Session, ids: list[int]) -> list[Suggestion]:
    """The suggestions in the order of ``ids``; the first missing id is a ``404``."""
    found = {s.id: s for s in db.scalars(sa.select(Suggestion).where(Suggestion.id.in_(ids)))}
    for suggestion_id in ids:
        if suggestion_id not in found:
            raise reference_not_found("suggestion_ids", suggestion_id)
    return [found[i] for i in ids]


def _check_orderable(branch: Branch, supplier: Supplier, suggestions: list[Suggestion], branch_id: int) -> None:
    """The ``409`` checks of LIB-SUG-26, in their order."""
    check_branch_active(branch)  # LIB-BR-04: before all other 409 checks
    if not supplier.is_active:
        raise Conflict("The supplier is inactive", code="SUPPLIER_INACTIVE", details={"id": supplier.id})
    for suggestion in suggestions:
        if suggestion.status != APPROVED:
            error = invalid_status(suggestion, "order")
            error.details["suggestion_id"] = suggestion.id
            raise error
    for suggestion in suggestions:
        if suggestion.branch_id != branch_id:
            raise Conflict(
                f"Suggestion {suggestion.id} is for another branch",
                code="SUGGESTION_BRANCH_MISMATCH",
                details={"suggestion_id": suggestion.id},
            )


def _order_lines(suggestions: list[Suggestion]) -> list[LineIn]:
    """One line per book: the summed quantity at the highest estimated price."""
    quantities: dict[int, int] = defaultdict(int)
    prices: dict[int, Decimal] = {}
    for suggestion in suggestions:
        assert suggestion.book_id is not None and suggestion.quantity is not None
        assert suggestion.estimated_price is not None
        quantities[suggestion.book_id] += suggestion.quantity
        prices[suggestion.book_id] = max(
            prices.get(suggestion.book_id, suggestion.estimated_price), suggestion.estimated_price
        )
    for book_id, quantity in quantities.items():
        if quantity > rules.MAX_LINE_QUANTITY:
            raise BusinessRuleViolation(
                f"The suggestions of a book add up to more than {rules.MAX_LINE_QUANTITY} copies",
                details={"book_id": book_id, "quantity": quantity},
            )
    return [LineIn(book_id=b, quantity=quantities[b], unit_price=prices[b]) for b in sorted(quantities)]


def _notify_ordered(db: Session, now: datetime.datetime, suggestions: list[Suggestion]) -> None:
    for suggestion in suggestions:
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
    """LIB-SUG-26, LIB-SUG-27: all or nothing."""
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise reference_not_found("supplier_id", supplier_id)
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    suggestions = _load_suggestions(db, suggestion_ids)
    _check_orderable(branch, supplier, suggestions, branch_id)
    lines = _order_lines(suggestions)

    purchase_order = purchasing.create_order(
        db, now, actor, supplier_id=supplier_id, branch_id=branch_id, lines=lines
    )
    by_id = sorted(suggestions, key=lambda s: s.id)
    for suggestion in by_id:
        suggestion.status = ORDERED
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
        details={"supplier_id": supplier_id, "branch_id": branch_id, "suggestion_ids": sorted(suggestion_ids)},
    )
    _notify_ordered(db, now, by_id)
    return purchase_order


def _expired(
    db: Session,
    status: str,
    column: InstrumentedAttribute[datetime.datetime | None],
    days: int,
    now: datetime.datetime,
) -> list[Suggestion]:
    """The suggestions with ``status`` whose ``column`` is more than ``days`` days old, ascending."""
    stmt = sa.select(Suggestion).where(Suggestion.status == status, column < now - datetime.timedelta(days=days))
    return list(db.scalars(stmt.order_by(Suggestion.id)))


def process(db: Session, now: datetime.datetime, actor: User) -> ProcessOut:
    """LIB-SUG-34."""
    submitted = _expired(db, SUBMITTED, Suggestion.submitted_at, rules.SUBMITTED_EXPIRY_DAYS, now)
    approved = _expired(db, APPROVED, Suggestion.reviewed_at, rules.APPROVED_EXPIRY_DAYS, now)
    for suggestion in [*submitted, *approved]:
        suggestion.status = EXPIRED
        notify_suggestion(
            db,
            now,
            suggestion.member_id,
            "suggestion_expired",
            f'Your suggestion "{suggestion.title}" expired.',
            suggestion_id=suggestion.id,
        )
    result = ProcessOut(expired_submitted=len(submitted), expired_approved=len(approved))
    audit_suggestion(
        db,
        now,
        actor.id,
        "suggestions_processed",
        None,
        result.model_dump() | {"suggestion_ids": [s.id for s in [*submitted, *approved]]},
    )
    return result
