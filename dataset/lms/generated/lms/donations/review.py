"""Suggestions and review of donations (LIB-DON-14 to LIB-DON-18)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book, Copy
from lms.core.errors import Conflict, ValidationFailed
from lms.donations import offers
from lms.donations.common import fmt_date, inactive_branch, invalid_status, required
from lms.donations.models import Donation, DonationItem, Donor
from lms.donations.notify import notify_donor
from lms.donations.rules import (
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

# The copy statuses that do not count as a copy the branch has.
GONE_COPY_STATUSES = ("lost", "withdrawn")


def _book_by_isbn(db: Session, isbn: str | None) -> Book | None:
    if isbn is None:
        return None
    return db.scalar(sa.select(Book).where(Book.isbn == isbn))


def _copies_at_branch(db: Session, book_id: int, branch_id: int) -> int:
    stmt = (
        sa.select(sa.func.count())
        .select_from(Copy)
        .where(Copy.book_id == book_id, Copy.home_branch_id == branch_id, Copy.status.not_in(GONE_COPY_STATUSES))
    )
    return db.scalar(stmt) or 0


def _suggest(item: DonationItem, book: Book | None, copies_at_branch: int, year: int) -> SuggestionOut:
    """The suggested decision for the item; ``book`` is the book with the ISBN of the item, if there is one."""
    if item.condition == "poor":
        return SuggestionOut(
            item_id=item.id, decision=DECISION_DECLINED, decline_reason=DECLINE_POOR_CONDITION, book_id=None
        )
    if item.publication_year < year - TOO_OLD_YEARS:
        return SuggestionOut(item_id=item.id, decision=DECISION_DECLINED, decline_reason=DECLINE_TOO_OLD, book_id=None)
    if book is not None and copies_at_branch >= DUPLICATE_COPIES:
        return SuggestionOut(
            item_id=item.id, decision=DECISION_DECLINED, decline_reason=DECLINE_DUPLICATE, book_id=book.id
        )
    if book is not None:
        return SuggestionOut(item_id=item.id, decision=DECISION_ACCEPTED, decline_reason=None, book_id=book.id)
    return SuggestionOut(item_id=item.id, decision=None, decline_reason=None, book_id=None)


def suggestions(db: Session, now: datetime.datetime, donation: Donation) -> SuggestionsOut:
    """LIB-DON-14."""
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
    """The validation problems of the entries (the 422 list); empty when the entries are valid."""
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
        if entry.decision == DECISION_ACCEPTED:
            book_id = required(entry.book_id, "book_id of an accepted review entry")
            accepted_quantity = required(entry.accepted_quantity, "accepted_quantity of an accepted review entry")
            if accepted_quantity > item.quantity:
                problems.append(
                    {"field": f"{field}.accepted_quantity", "problem": "accepted_quantity must not exceed quantity"}
                )
            if db.get(Book, book_id) is None:
                problems.append({"field": f"{field}.book_id", "problem": f"book {book_id} does not exist"})
    if not problems and seen != set(items):
        problems.append({"field": "items", "problem": "every item of the donation must be decided"})
    return problems


def _require_reviewable(
    db: Session, donation: Donation, items: dict[int, DonationItem], entries: list[ReviewItemIn]
) -> None:
    """The state checks of a review, in this order: status, ISBN of an accepted book, branch active."""
    if donation.status != STATUS_OFFERED:
        raise invalid_status(donation, "review")
    for entry in entries:
        item = items[entry.item_id]
        if entry.decision != DECISION_ACCEPTED or item.isbn is None:
            continue
        book_id = required(entry.book_id, "book_id of an accepted review entry")
        book = required(db.get(Book, book_id), f"book {book_id} of an accepted review entry")
        if book.isbn != item.isbn:
            raise Conflict(
                f"The ISBN of item {item.id} differs from the ISBN of book {book.id}",
                code="ISBN_MISMATCH",
                details={"item_id": item.id},
            )
    branch = required(db.get(Branch, donation.branch_id), f"branch {donation.branch_id} of donation {donation.id}")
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
    """Set the review time and the status; a donation with accepted items is expected within some days."""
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
    notify_donor(db, now, donor, "donation_reviewed", text, donation)


def review(
    db: Session, now: datetime.datetime, actor: User, donation: Donation, entries: list[ReviewItemIn]
) -> Donation:
    """LIB-DON-16 to LIB-DON-18.

    The order of the checks decides the error: the 422 problems, the status, the ISBN mismatch, the branch."""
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
