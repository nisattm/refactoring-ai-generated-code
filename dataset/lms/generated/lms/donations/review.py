"""Suggestions and review of donations."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.catalog.models import Book, Copy
from lms.core.errors import Conflict, ValidationFailed
from lms.donations import offers
from lms.donations.common import fmt_date, inactive_branch, invalid_status
from lms.donations.models import Donation, DonationItem, Donor
from lms.donations.rules import (
    CONDITION_POOR,
    DECISION_ACCEPTED,
    DECISION_DECLINED,
    DECISION_PENDING,
    DECLINE_DUPLICATE,
    DECLINE_POOR_CONDITION,
    DECLINE_TOO_OLD,
    DUPLICATE_COPIES,
    EXPECTED_DAYS,
    STATUS_ACCEPTED,
    STATUS_OFFERED,
    STATUS_REJECTED,
    TOO_OLD_YEARS,
)
from lms.donations.schemas import ReviewItemIn, SuggestionOut, SuggestionsOut
from lms.donations.support import get_book, get_branch, notify_donor

# Copies in these statuses are not on the shelf, so they do not count as duplicates.
UNAVAILABLE_COPY_STATUSES = ("lost", "withdrawn")

NOTIFY_REVIEWED = "donation_reviewed"


def _book_by_isbn(db: Session, isbn: str | None) -> Book | None:
    if isbn is None:
        return None
    return db.scalar(sa.select(Book).where(Book.isbn == isbn))


def _copies_at_branch(db: Session, book_id: int, branch_id: int) -> int:
    stmt = (
        sa.select(sa.func.count())
        .select_from(Copy)
        .where(
            Copy.book_id == book_id,
            Copy.home_branch_id == branch_id,
            Copy.status.not_in(UNAVAILABLE_COPY_STATUSES),
        )
    )
    return db.scalar(stmt) or 0


def _suggest(item: DonationItem, book: Book | None, copies_at_branch: int, year: int) -> SuggestionOut:
    """The suggested decision for a pending item; no decision when nothing speaks for or against it."""
    if item.condition == CONDITION_POOR:
        return SuggestionOut(
            item_id=item.id, decision=DECISION_DECLINED, decline_reason=DECLINE_POOR_CONDITION, book_id=None
        )
    if item.publication_year < year - TOO_OLD_YEARS:
        return SuggestionOut(
            item_id=item.id, decision=DECISION_DECLINED, decline_reason=DECLINE_TOO_OLD, book_id=None
        )
    if book is None:
        return SuggestionOut(item_id=item.id, decision=None, decline_reason=None, book_id=None)
    if copies_at_branch >= DUPLICATE_COPIES:
        return SuggestionOut(
            item_id=item.id, decision=DECISION_DECLINED, decline_reason=DECLINE_DUPLICATE, book_id=book.id
        )
    return SuggestionOut(item_id=item.id, decision=DECISION_ACCEPTED, decline_reason=None, book_id=book.id)


def suggestions(db: Session, now: datetime.datetime, donation: Donation) -> SuggestionsOut:
    result: list[SuggestionOut] = []
    for item in offers.items_of(db, donation.id):
        if item.decision != DECISION_PENDING:
            continue
        book = _book_by_isbn(db, item.isbn)
        copies = _copies_at_branch(db, book.id, donation.branch_id) if book is not None else 0
        result.append(_suggest(item, book, copies, now.year))
    return SuggestionsOut(items=result)


def _collect_problems(
    db: Session, items: dict[int, DonationItem], entries: list[ReviewItemIn]
) -> list[dict[str, str]]:
    """The problems of the request itself (the 422 list); empty when the entries are well-formed."""
    problems: list[dict[str, str]] = []
    seen: set[int] = set()
    for index, entry in enumerate(entries):
        field = f"items.{index}"
        item = items.get(entry.item_id)
        if item is None:
            problems.append({"field": f"{field}.item_id", "problem": "not an item of this donation"})
            continue
        if entry.item_id in seen:
            problems.append({"field": f"{field}.item_id", "problem": "item decided more than once"})
        seen.add(entry.item_id)
        if entry.decision != DECISION_ACCEPTED:
            continue
        if entry.accepted_quantity is not None and entry.accepted_quantity > item.quantity:
            problems.append(
                {"field": f"{field}.accepted_quantity", "problem": "accepted_quantity must not exceed quantity"}
            )
        if entry.book_id is not None and db.get(Book, entry.book_id) is None:
            problems.append({"field": f"{field}.book_id", "problem": f"book {entry.book_id} does not exist"})
    if not problems and seen != set(items):
        problems.append({"field": "items", "problem": "every item of the donation must be decided"})
    return problems


def _require_reviewable(
    db: Session, donation: Donation, items: dict[int, DonationItem], entries: list[ReviewItemIn]
) -> None:
    """The state checks of a review, in the order that decides which error is returned."""
    if donation.status != STATUS_OFFERED:
        raise invalid_status(donation, "review")
    for entry in entries:
        item = items[entry.item_id]
        if entry.decision != DECISION_ACCEPTED or item.isbn is None:
            continue
        book = get_book(db, entry.book_id)
        if book.isbn != item.isbn:
            raise Conflict(
                f"The ISBN of item {item.id} differs from the ISBN of book {book.id}",
                code="ISBN_MISMATCH",
                details={"item_id": item.id},
            )
    branch = get_branch(db, donation.branch_id)
    if not branch.is_active:
        raise inactive_branch(branch, "branch_id")


def _apply_decisions(items: dict[int, DonationItem], entries: list[ReviewItemIn]) -> None:
    for entry in entries:
        item = items[entry.item_id]
        item.decision = entry.decision
        if entry.decision == DECISION_ACCEPTED:
            item.book_id = entry.book_id
            item.accepted_quantity = entry.accepted_quantity
            item.estimated_value = entry.estimated_value
            item.decline_reason = None
        else:
            item.decline_reason = entry.decline_reason


def _close_review(donation: Donation, now: datetime.datetime, accepted: int) -> None:
    """The donation is rejected when no item was accepted; otherwise it is expected by a date."""
    donation.reviewed_at = now
    if accepted == 0:
        donation.status = STATUS_REJECTED
    else:
        donation.status = STATUS_ACCEPTED
        donation.expected_by = now.date() + datetime.timedelta(days=EXPECTED_DAYS)


def _notify_reviewed(
    db: Session, now: datetime.datetime, donation: Donation, accepted: int, declined: int
) -> None:
    donor = db.get(Donor, donation.donor_id)
    text = f"Your donation {donation.id} was reviewed: {accepted} item(s) accepted, {declined} item(s) declined."
    notify_donor(db, now, donor, NOTIFY_REVIEWED, text, donation)


def review(
    db: Session, now: datetime.datetime, actor: User, donation: Donation, entries: list[ReviewItemIn]
) -> Donation:
    items = {i.id: i for i in offers.items_of(db, donation.id)}
    problems = _collect_problems(db, items, entries)
    if problems:
        raise ValidationFailed(problems)
    _require_reviewable(db, donation, items, entries)
    _apply_decisions(items, entries)
    accepted = sum(1 for i in items.values() if i.decision == DECISION_ACCEPTED)
    declined = len(items) - accepted
    _close_review(donation, now, accepted)
    record(
        db,
        at=now,
        event="donation_reviewed",
        actor_user_id=actor.id,
        entity_type="donation",
        entity_id=donation.id,
        details={
            "status": donation.status,
            "accepted": accepted,
            "declined": declined,
            "expected_by": fmt_date(donation.expected_by),
        },
    )
    _notify_reviewed(db, now, donation, accepted, declined)
    return donation
