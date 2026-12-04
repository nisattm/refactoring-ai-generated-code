"""Review of suggestions: approve, reject, merge, change an approval."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.catalog.models import Book
from lms.core.errors import Conflict, Forbidden, ValidationFailed, reference_not_found
from lms.core.money import format_amount
from lms.notifications.service import notify_suggestion
from lms.suggestions import arrival, rules
from lms.suggestions.checks import invalid_status
from lms.suggestions.common import apply_fields, record_suggestion_event, resource_not_found
from lms.suggestions.models import Suggestion, Support
from lms.suggestions.views import supporters_of


def _event(
    db: Session, now: datetime.datetime, actor: User, event: str, suggestion: Suggestion, details: dict[str, Any]
) -> None:
    record_suggestion_event(db, now, actor.id, event, suggestion.id, details)


def _notify(db: Session, now: datetime.datetime, suggestion: Suggestion, kind: str, text: str) -> None:
    """Tell the member who made the suggestion about a decision."""
    notify_suggestion(db, now, suggestion.member_id, kind, text, suggestion_id=suggestion.id)


def check_approval_rights(actor: User, quantity: int, price: Decimal) -> None:
    """A total (quantity times price) above the librarian limit is for administrators only."""
    if actor.role != rules.ADMIN_ROLE and quantity * price > rules.LIBRARIAN_LIMIT:
        raise Forbidden(f"Approvals above {rules.LIBRARIAN_LIMIT} need an administrator")


# --- approve ------------------------------------------------------------------------------------


def _apply_approval(
    suggestion: Suggestion,
    now: datetime.datetime,
    book: Book,
    quantity: int,
    estimated_price: Decimal,
    review_note: str,
) -> None:
    suggestion.status = rules.APPROVED
    suggestion.reviewed_at = now
    suggestion.book_id = book.id
    suggestion.quantity = quantity
    suggestion.estimated_price = estimated_price
    suggestion.review_note = review_note


def approve(
    db: Session,
    now: datetime.datetime,
    actor: User,
    suggestion: Suggestion,
    *,
    book: Book,
    quantity: int,
    estimated_price: Decimal,
    review_note: str,
) -> Suggestion:
    if not suggestion.is_submitted:
        raise invalid_status(suggestion, "approve")
    if suggestion.isbn is not None and suggestion.isbn != book.isbn:
        raise Conflict(
            "The ISBN of the suggestion differs from the ISBN of the book",
            code="ISBN_MISMATCH",
            details={"suggestion_isbn": suggestion.isbn, "book_isbn": book.isbn, "book_id": book.id},
        )
    _apply_approval(suggestion, now, book, quantity, estimated_price, review_note)
    _event(
        db,
        now,
        actor,
        "suggestion_approved",
        suggestion,
        {
            "book_id": book.id,
            "quantity": quantity,
            "estimated_price": format_amount(estimated_price),
            "review_note": review_note,
        },
    )
    _notify(
        db,
        now,
        suggestion,
        "suggestion_approved",
        f'Your suggestion "{suggestion.title}" was approved and will be ordered.',
    )
    return suggestion


# --- change an approval -------------------------------------------------------------------------


def _approved_figures(suggestion: Suggestion) -> tuple[int, Decimal]:
    """Quantity and estimated price of an approved suggestion (an approval always sets both)."""
    if suggestion.quantity is None or suggestion.estimated_price is None:
        raise invalid_status(suggestion, "change the approval of")
    return suggestion.quantity, suggestion.estimated_price


def _format_diff(diff: dict[str, Any]) -> dict[str, Any]:
    """The diff for the audit log, with the amounts of the price change as text."""
    if "estimated_price" in diff:
        diff = {**diff, "estimated_price": {k: format_amount(v) for k, v in diff["estimated_price"].items()}}
    return diff


def change_approval(
    db: Session, now: datetime.datetime, actor: User, suggestion: Suggestion, fields: dict[str, Any]
) -> Suggestion:
    if not suggestion.is_approved:
        raise invalid_status(suggestion, "change the approval of")
    current_quantity, current_price = _approved_figures(suggestion)
    check_approval_rights(
        actor, fields.get("quantity", current_quantity), fields.get("estimated_price", current_price)
    )
    diff = apply_fields(suggestion, fields)
    _event(db, now, actor, "suggestion_approval_changed", suggestion, _format_diff(diff))
    return suggestion


# --- reject -------------------------------------------------------------------------------------


def _check_already_owned(db: Session, reject_reason: str, book_id: int | None) -> int | None:
    """For the reason ``already_owned`` the request must name an existing book (``422``, then ``404``); returns that
    book id. For other reasons returns ``None``."""
    if reject_reason != rules.ALREADY_OWNED:
        return None
    if book_id is None:
        raise ValidationFailed.single("book_id", f"book_id is required when the reason is {rules.ALREADY_OWNED}")
    if db.get(Book, book_id) is None:
        raise reference_not_found("book_id", book_id)
    return book_id


def reject(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    suggestion: Suggestion,
    *,
    reject_reason: str,
    review_note: str,
    book_id: int | None,
) -> Suggestion:
    owned_book_id = _check_already_owned(db, reject_reason, book_id)
    if suggestion.status not in rules.SUBMITTED_OR_APPROVED:
        raise invalid_status(suggestion, "reject")
    old = suggestion.status
    suggestion.status = rules.REJECTED
    suggestion.reject_reason = reject_reason
    suggestion.review_note = review_note
    suggestion.reviewed_at = now
    _event(
        db,
        now,
        actor,
        "suggestion_rejected",
        suggestion,
        {
            "status": {"old": old, "new": rules.REJECTED},
            "reject_reason": reject_reason,
            "review_note": review_note,
            "book_id": book_id,
        },
    )
    _notify(
        db,
        now,
        suggestion,
        "suggestion_rejected",
        f'Your suggestion "{suggestion.title}" was rejected (reason: {reject_reason}).',
    )
    if owned_book_id is not None:
        arrival.create_reservations(db, now, actor, holidays, suggestion, owned_book_id)
    return suggestion


# --- merge --------------------------------------------------------------------------------------


def _move_supporters(db: Session, now: datetime.datetime, source: Suggestion, target: Suggestion) -> None:
    """The member and the supporters of ``source`` support ``target`` instead, unless they already take part in it
    (as owner or supporter). The member of ``source`` always wants a reservation."""
    already_in = {s.member_id for s in supporters_of(db, target.id)} | {target.member_id}
    moving: dict[int, bool] = {source.member_id: True}
    for support in supporters_of(db, source.id):
        moving.setdefault(support.member_id, support.reserve_on_arrival)
    db.execute(sa.delete(Support).where(Support.suggestion_id == source.id))
    for member_id, reserve in moving.items():
        if member_id not in already_in:
            db.add(Support(suggestion_id=target.id, member_id=member_id, reserve_on_arrival=reserve, created_at=now))


def merge(db: Session, now: datetime.datetime, actor: User, source: Suggestion, target_id: int) -> Suggestion:
    target = db.get(Suggestion, target_id)
    if target is None:
        raise resource_not_found("suggestion", target_id)
    if not source.is_submitted:
        raise invalid_status(source, "merge")
    if target.status not in rules.SUBMITTED_OR_APPROVED:
        raise invalid_status(target, "merge into")
    _move_supporters(db, now, source, target)
    source.status = rules.MERGED
    source.merged_into_id = target.id
    db.flush()
    _event(db, now, actor, "suggestion_merged", source, {"into_suggestion_id": target.id})
    return target
