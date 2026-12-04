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
from lms.suggestions import arrival, rules
from lms.suggestions.common import apply_fields, notify_owner, suggestion_event, suggestion_not_found
from lms.suggestions.models import Suggestion, Support
from lms.suggestions.service import invalid_status, supporters_of


def check_approval_rights(actor: User, quantity: int, price: Decimal) -> None:
    """A total above ``rules.LIBRARIAN_LIMIT`` is for admins only."""
    if actor.role != rules.ADMIN_ROLE and quantity * price > rules.LIBRARIAN_LIMIT:
        raise Forbidden(f"Approvals above {rules.LIBRARIAN_LIMIT} need an administrator")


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
    suggestion.approve(
        book_id=book.id, quantity=quantity, estimated_price=estimated_price, review_note=review_note, now=now
    )
    suggestion_event(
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
    notify_owner(
        db,
        now,
        suggestion,
        "suggestion_approved",
        f'Your suggestion "{suggestion.title}" was approved and will be ordered.',
    )
    return suggestion


def _format_diff(diff: dict[str, Any]) -> dict[str, Any]:
    """The diff of an approval change for the audit log: amounts as text with two decimals."""
    if "estimated_price" in diff:
        diff["estimated_price"] = {k: format_amount(v) for k, v in diff["estimated_price"].items()}
    return diff


def change_approval(
    db: Session, now: datetime.datetime, actor: User, suggestion: Suggestion, fields: dict[str, Any]
) -> Suggestion:
    if not suggestion.is_approved:
        raise invalid_status(suggestion, "change the approval of")
    current = suggestion.approval()
    quantity = fields.get("quantity", current.quantity)
    price = fields.get("estimated_price", current.estimated_price)
    check_approval_rights(actor, quantity, price)
    diff = _format_diff(apply_fields(suggestion, fields))
    suggestion_event(db, now, actor, "suggestion_approval_changed", suggestion, diff)
    return suggestion


def _check_already_owned(db: Session, reject_reason: str, book_id: int | None) -> None:
    """The reason ``already_owned`` needs the book that the library owns: no ``book_id`` is a ``422``, an unknown
    book a ``404``."""
    if reject_reason != rules.ALREADY_OWNED:
        return
    if book_id is None:
        raise ValidationFailed.single("book_id", "book_id is required when the reason is already_owned")
    if db.get(Book, book_id) is None:
        raise reference_not_found("book_id", book_id)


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
    _check_already_owned(db, reject_reason, book_id)
    if suggestion.status not in rules.SUBMITTED_OR_APPROVED:
        raise invalid_status(suggestion, "reject")
    old = suggestion.status
    suggestion.status = rules.REJECTED
    suggestion.reject_reason = reject_reason
    suggestion.review_note = review_note
    suggestion.reviewed_at = now
    suggestion_event(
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
    notify_owner(
        db,
        now,
        suggestion,
        "suggestion_rejected",
        f'Your suggestion "{suggestion.title}" was rejected (reason: {reject_reason}).',
    )
    if reject_reason == rules.ALREADY_OWNED and book_id is not None:  # book_id was checked above
        arrival.create_reservations(db, now, actor, holidays, suggestion, book_id)
    return suggestion


def _move_supporters(db: Session, now: datetime.datetime, source: Suggestion, target: Suggestion) -> None:
    """The member and the supporters of ``source`` support ``target`` instead, unless they are its member or
    supporters already."""
    already = {s.member_id for s in supporters_of(db, target.id)} | {target.member_id}
    moving: dict[int, bool] = {source.member_id: True}
    for support in supporters_of(db, source.id):
        moving.setdefault(support.member_id, support.reserve_on_arrival)
    db.execute(sa.delete(Support).where(Support.suggestion_id == source.id))
    for member_id, reserve in moving.items():
        if member_id not in already:
            db.add(Support(suggestion_id=target.id, member_id=member_id, reserve_on_arrival=reserve, created_at=now))


def merge(db: Session, now: datetime.datetime, actor: User, source: Suggestion, target_id: int) -> Suggestion:
    target = db.get(Suggestion, target_id)
    if target is None:
        raise suggestion_not_found(target_id)
    if not source.is_submitted:
        raise invalid_status(source, "merge")
    if target.status not in rules.SUBMITTED_OR_APPROVED:
        raise invalid_status(target, "merge into")
    _move_supporters(db, now, source, target)
    source.status = rules.MERGED
    source.merged_into_id = target.id
    db.flush()
    suggestion_event(db, now, actor, "suggestion_merged", source, {"into_suggestion_id": target.id})
    return target
