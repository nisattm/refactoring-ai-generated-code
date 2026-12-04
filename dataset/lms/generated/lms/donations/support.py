"""Lookups and notifications shared by the donation services.

The lookups are for rows that must exist because another row refers to them; a missing row is an internal error,
not a client error. This file uses the branch, catalog and notification modules, so ``usage.py`` must not import it.
"""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.donations.models import Donation, Donor, InconsistentDataError
from lms.notifications.service import notify_donation


def get_branch(db: Session, branch_id: int) -> Branch:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise InconsistentDataError(f"Branch {branch_id} does not exist")
    return branch


def get_donor(db: Session, donor_id: int) -> Donor:
    donor = db.get(Donor, donor_id)
    if donor is None:
        raise InconsistentDataError(f"Donor {donor_id} does not exist")
    return donor


def get_book(db: Session, book_id: int | None) -> Book:
    book = db.get(Book, book_id) if book_id is not None else None
    if book is None:
        raise InconsistentDataError(f"Book {book_id} does not exist")
    return book


def notify_donor(
    db: Session, now: datetime.datetime, donor: Donor | None, kind: str, text: str, donation: Donation
) -> None:
    """Notify the member of the donor; a donor without a member gets nothing."""
    if donor is None or donor.member_id is None:
        return
    notify_donation(db, now, donor.member_id, kind, text, donation_id=donation.id)
