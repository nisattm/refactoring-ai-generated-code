"""Review of suggestions: approve, reject, merge, change an approval."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.models import User
from lms.catalog.models import Book
from lms.core.errors import Conflict, Forbidden, ValidationFailed, reference_not_found
from lms.core.money import format_amount
from lms.notifications.service import notify_suggestion
from lms.suggestions import arrival, rules
from lms.suggestions.checks import invalid_status
from lms.suggestions.common import approval_of, get_suggestion_or_404, record_event
from lms.suggestions.models import Suggestion, Support
from lms.suggestions.views import supporters_of


def check_approval_rights(actor: User, quantity: int, price: Decimal) -> None:
    """A total above the limit of a librarian is for admins only."""
    if actor.role != rules.ADMIN_ROLE and quantity * price > rules.LIBRARIAN_LIMIT:
        raise Forbidden(f"Approvals above {rules.LIBRARIAN_LIMIT} need an administrator")


def _notify_approved(db: Session, now: datetime.datetime, suggestion: Suggestion) -> None:
    notify_suggestion(
        db,
        now,
        suggestion.member_id,
        "suggestion_approved",
        f'Your suggestion "{suggestion.title}" was approved and will be ordered.',
        suggestion_id=suggestion.id,
    )


def _notify_rejected(db: Session, now: datetime.datetime, suggestion: Suggestion, reject_reason: str) -> None:
    notify_suggestion(
        db,
        now,
        suggestion.member_id,
        "suggestion_rejected",
        f'Your suggestion "{suggestion.title}" was rejected (reason: {reject_reason}).',
        suggestion_id=suggestion.id,
    )


def _apply_approval(
    suggestion: Suggestion, now: datetime.datetime, book: Book, quantity: int, estimated_price: Decimal, note: str
) -> None:
    suggestion.status = rules.APPROVED
    suggestion.reviewed_at = now
    suggestion.book_id = book.id
    suggestion.quantity = quantity
    suggestion.estimated_price = estimated_price
    suggestion.review_note = note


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
    record_event(
        db,
        now,
        actor.id,
        "suggestion_approved",
        suggestion.id,
        {
            "book_id": book.id,
            "quantity": quantity,
            "estimated_price": format_amount(estimated_price),
            "review_note": review_note,
        },
    )
    _notify_approved(db, now, suggestion)
    return suggestion


def _format_diff(diff: dict[str, Any]) -> dict[str, Any]:
    """The diff of an approval for the audit log: the old and new price as amounts."""
    if "estimated_price" in diff:
        diff["estimated_price"] = {k: format_amount(v) for k, v in diff["estimated_price"].items()}
    return diff


def change_approval(
    db: Session, now: datetime.datetime, actor: User, suggestion: Suggestion, fields: dict[str, Any]
) -> Suggestion:
    if not suggestion.is_approved:
        raise invalid_status(suggestion, "change the approval of")
    current = approval_of(suggestion)
    quantity = fields.get("quantity", current.quantity)
    price = fields.get("estimated_price", current.estimated_price)
    check_approval_rights(actor, quantity, price)
    diff = changes({name: getattr(suggestion, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(suggestion, name, value)
    record_event(db, now, actor.id, "suggestion_approval_changed", suggestion.id, _format_diff(diff))
    return suggestion


def _check_already_owned(db: Session, reject_reason: str, book_id: int | None) -> int | None:
    """For the reason ``already_owned`` the request must name an existing book; returns its id (``None`` for
    other reasons)."""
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
    if suggestion.status not in rules.REVIEWABLE_STATUSES:
        raise invalid_status(suggestion, "reject")
    old = suggestion.status
    suggestion.status = rules.REJECTED
    suggestion.reject_reason = reject_reason
    suggestion.review_note = review_note
    suggestion.reviewed_at = now
    record_event(
        db,
        now,
        actor.id,
        "suggestion_rejected",
        suggestion.id,
        {
            "status": {"old": old, "new": rules.REJECTED},
            "reject_reason": reject_reason,
            "review_note": review_note,
            "book_id": book_id,
        },
    )
    _notify_rejected(db, now, suggestion, reject_reason)
    if owned_book_id is not None:
        arrival.create_reservations(db, now, actor, holidays, suggestion, owned_book_id)
    return suggestion


def _move_supporters(db: Session, now: datetime.datetime, source: Suggestion, target: Suggestion) -> None:
    """The member and the supporters of ``source`` become supporters of ``target``, unless they already are the
    member or a supporter of it."""
    already = {s.member_id for s in supporters_of(db, target.id)} | {target.member_id}
    moving: dict[int, bool] = {source.member_id: True}  # member id -> reserve_on_arrival
    for support in supporters_of(db, source.id):
        moving.setdefault(support.member_id, support.reserve_on_arrival)
    db.execute(sa.delete(Support).where(Support.suggestion_id == source.id))
    for member_id, reserve in moving.items():
        if member_id not in already:
            db.add(Support(suggestion_id=target.id, member_id=member_id, reserve_on_arrival=reserve, created_at=now))


def merge(db: Session, now: datetime.datetime, actor: User, source: Suggestion, target_id: int) -> Suggestion:
    target = get_suggestion_or_404(db, target_id)
    if not source.is_submitted:
        raise invalid_status(source, "merge")
    if target.status not in rules.REVIEWABLE_STATUSES:
        raise invalid_status(target, "merge into")
    _move_supporters(db, now, source, target)
    source.status = rules.MERGED
    source.merged_into_id = target.id
    db.flush()
    record_event(db, now, actor.id, "suggestion_merged", source.id, {"into_suggestion_id": target.id})
    return target
