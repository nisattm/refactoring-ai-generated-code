"""Suggestions and review of donations (LIB-DON-14 to LIB-DON-18)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book, Copy
from lms.core.errors import Conflict, ValidationFailed
from lms.donations import offers
from lms.donations.common import audit, branch_inactive, invalid_status, iso_or_none, notify_donor
from lms.donations.models import (
    DECISION_ACCEPTED,
    DECISION_DECLINED,
    DECISION_PENDING,
    DECLINE_DUPLICATE,
    DECLINE_POOR_CONDITION,
    DECLINE_TOO_OLD,
    STATUS_ACCEPTED,
    STATUS_OFFERED,
    STATUS_REJECTED,
    Donation,
    DonationItem,
    Donor,
)
from lms.donations.rules import DUPLICATE_COPIES, EXPECTED_DAYS, TOO_OLD_YEARS
from lms.donations.schemas import ReviewItemIn, SuggestionOut, SuggestionsOut

_UNAVAILABLE_COPY_STATUSES = ("lost", "withdrawn")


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
            Copy.status.not_in(_UNAVAILABLE_COPY_STATUSES),
        )
    )
    return db.scalar(stmt) or 0


def _suggest(db: Session, now: datetime.datetime, item: DonationItem, branch_id: int) -> SuggestionOut:
    book = _book_by_isbn(db, item.isbn)
    if item.condition == "poor":
        return SuggestionOut(
            item_id=item.id, decision=DECISION_DECLINED, decline_reason=DECLINE_POOR_CONDITION, book_id=None
        )
    if item.publication_year < now.year - TOO_OLD_YEARS:
        return SuggestionOut(item_id=item.id, decision=DECISION_DECLINED, decline_reason=DECLINE_TOO_OLD, book_id=None)
    if book is None:
        return SuggestionOut(item_id=item.id, decision=None, decline_reason=None, book_id=None)
    if _copies_at_branch(db, book.id, branch_id) >= DUPLICATE_COPIES:
        return SuggestionOut(
            item_id=item.id, decision=DECISION_DECLINED, decline_reason=DECLINE_DUPLICATE, book_id=book.id
        )
    return SuggestionOut(item_id=item.id, decision=DECISION_ACCEPTED, decline_reason=None, book_id=book.id)


def suggestions(db: Session, now: datetime.datetime, donation: Donation) -> SuggestionsOut:
    """LIB-DON-14."""
    return SuggestionsOut(
        items=[
            _suggest(db, now, item, donation.branch_id)
            for item in offers.items_of(db, donation.id)
            if item.decision == DECISION_PENDING
        ]
    )


def _review_problems(
    db: Session, items: dict[int, DonationItem], entries: list[ReviewItemIn]
) -> list[dict[str, str]]:
    """The 422 problems of the entries: unknown or repeated items, quantities, books and undecided items."""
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
            assert entry.book_id is not None and entry.accepted_quantity is not None
            if entry.accepted_quantity > item.quantity:
                problems.append(
                    {"field": f"{field}.accepted_quantity", "problem": "accepted_quantity must not exceed quantity"}
                )
            if db.get(Book, entry.book_id) is None:
                problems.append({"field": f"{field}.book_id", "problem": f"book {entry.book_id} does not exist"})
    if not problems and seen != set(items):
        problems.append({"field": "items", "problem": "every item of the donation must be decided"})
    return problems


def _check_isbns(db: Session, items: dict[int, DonationItem], entries: list[ReviewItemIn]) -> None:
    for entry in entries:
        item = items[entry.item_id]
        if entry.decision != DECISION_ACCEPTED or item.isbn is None:
            continue
        book = db.get(Book, entry.book_id)
        assert book is not None
        if book.isbn != item.isbn:
            raise Conflict(
                f"The ISBN of item {item.id} differs from the ISBN of book {book.id}",
                code="ISBN_MISMATCH",
                details={"item_id": item.id},
            )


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


def _notify_reviewed(
    db: Session, now: datetime.datetime, donation: Donation, accepted: int, declined: int
) -> None:
    donor = db.get(Donor, donation.donor_id)
    if donor is None:
        return
    notify_donor(
        db,
        now,
        donor,
        "donation_reviewed",
        f"Your donation {donation.id} was reviewed: {accepted} item(s) accepted, {declined} item(s) declined.",
        donation.id,
    )


def review(
    db: Session, now: datetime.datetime, actor: User, donation: Donation, entries: list[ReviewItemIn]
) -> Donation:
    """LIB-DON-16 to LIB-DON-18."""
    items = {i.id: i for i in offers.items_of(db, donation.id)}
    problems = _review_problems(db, items, entries)
    if problems:
        raise ValidationFailed(problems)

    if donation.status != STATUS_OFFERED:
        raise invalid_status(donation, "review")
    _check_isbns(db, items, entries)
    branch = db.get(Branch, donation.branch_id)
    assert branch is not None
    if not branch.is_active:
        raise branch_inactive(branch)

    _apply_decisions(items, entries)
    accepted = sum(1 for i in items.values() if i.decision == DECISION_ACCEPTED)
    declined = len(items) - accepted
    donation.reviewed_at = now
    if accepted == 0:
        donation.status = STATUS_REJECTED
    else:
        donation.status = STATUS_ACCEPTED
        donation.expected_by = now.date() + datetime.timedelta(days=EXPECTED_DAYS)
    audit(
        db,
        now,
        actor.id,
        "donation_reviewed",
        "donation",
        donation.id,
        {
            "status": donation.status,
            "accepted": accepted,
            "declined": declined,
            "expected_by": iso_or_none(donation.expected_by),
        },
    )
    _notify_reviewed(db, now, donation, accepted, declined)
    return donation
