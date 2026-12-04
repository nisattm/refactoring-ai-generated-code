"""Light-weight lookups of the donations package, used by other modules (members, branches, purchasing, catalog)
and by the package itself.

Imports only models, rules, the shared helpers in ``common.py`` and the audit log, so that the other modules can
use it without import cycles."""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import ZERO, format_amount
from lms.donations.common import cancel_donation
from lms.donations.models import Donation, DonationItem, Donor, Receiving
from lms.donations.rules import (
    CANCEL_REASON_MEMBER_DEACTIVATED,
    DECISION_ACCEPTED,
    LEVEL_NONE,
    OPEN_STATUSES,
    PENDING_RECEIVE_STATUSES,
    STATUS_OFFERED,
    level_of,
)
from lms.donations.summary import DonationSummaryOut


# --- values and levels ----------------------------------------------------------------------


def year_bounds(year: int) -> tuple[datetime.date, datetime.date]:
    """The first and the last day of the year."""
    return datetime.date(year, 1, 1), datetime.date(year, 12, 31)


def year_values(db: Session, year: int, donor_ids: list[int] | None = None) -> dict[int, Decimal]:
    """The value per donor of the receivings with ``received_on`` in ``year``."""
    first, last = year_bounds(year)
    stmt = (
        sa.select(Donation.donor_id, Receiving.value)
        .join(Donation, Donation.id == Receiving.donation_id)
        .where(Receiving.received_on >= first, Receiving.received_on <= last)
    )
    if donor_ids is not None:
        stmt = stmt.where(Donation.donor_id.in_(donor_ids))
    totals: dict[int, Decimal] = defaultdict(lambda: ZERO)
    # The sum stays in Python: the money column is not a plain number type in the database.
    for donor_id, value in db.execute(stmt):
        totals[donor_id] += value
    return dict(totals)


def year_copies(db: Session, year: int) -> dict[int, int]:
    """The number of copies per donor of the receivings with ``received_on`` in ``year``."""
    first, last = year_bounds(year)
    stmt = (
        sa.select(Donation.donor_id, sa.func.sum(Receiving.copies))
        .join(Donation, Donation.id == Receiving.donation_id)
        .where(Receiving.received_on >= first, Receiving.received_on <= last)
        .group_by(Donation.donor_id)
    )
    return {donor_id: int(count) for donor_id, count in db.execute(stmt)}


def donor_year_value(db: Session, donor_id: int, year: int) -> Decimal:
    return year_values(db, year, [donor_id]).get(donor_id, ZERO)


def donor_copies_received(db: Session, donor_id: int) -> int:
    stmt = (
        sa.select(sa.func.coalesce(sa.func.sum(Receiving.copies), 0))
        .join(Donation, Donation.id == Receiving.donation_id)
        .where(Donation.donor_id == donor_id)
    )
    return int(db.scalar(stmt) or 0)


def open_donation_ids(db: Session, donor_id: int) -> list[int]:
    stmt = (
        sa.select(Donation.id)
        .where(Donation.donor_id == donor_id, Donation.status.in_(OPEN_STATUSES))
        .order_by(Donation.id)
    )
    return list(db.scalars(stmt))


def count_open_donations(db: Session, donor_id: int) -> int:
    stmt = (
        sa.select(sa.func.count())
        .select_from(Donation)
        .where(Donation.donor_id == donor_id, Donation.status.in_(OPEN_STATUSES))
    )
    return db.scalar(stmt) or 0


def donor_of_member(db: Session, member_id: int) -> Donor | None:
    return db.scalar(sa.select(Donor).where(Donor.member_id == member_id))


# --- effects on other modules ---------------------------------------------------------------


def branch_has_open_donations(db: Session, branch_id: int) -> bool:
    stmt = sa.select(Donation.id).where(Donation.branch_id == branch_id, Donation.status.in_(OPEN_STATUSES)).limit(1)
    return db.scalar(stmt) is not None


def book_has_items(db: Session, book_id: int) -> bool:
    return db.scalar(sa.select(DonationItem.id).where(DonationItem.book_id == book_id).limit(1)) is not None


def pending_book_ids(db: Session, branch_id: int, book_ids: list[int]) -> list[int]:
    """The books (ascending) with an accepted item that is not fully received in an ``accepted`` or
    ``partially_received`` donation for the branch."""
    if not book_ids:
        return []
    stmt = (
        sa.select(DonationItem.book_id)
        .join(Donation, Donation.id == DonationItem.donation_id)
        .where(
            Donation.branch_id == branch_id,
            Donation.status.in_(PENDING_RECEIVE_STATUSES),
            DonationItem.decision == DECISION_ACCEPTED,
            DonationItem.book_id.in_(book_ids),
            DonationItem.received_quantity < DonationItem.accepted_quantity,
        )
        .distinct()
        .order_by(DonationItem.book_id)
    )
    return list(db.scalars(stmt))


def on_member_deactivated(db: Session, now: datetime.datetime, actor_user_id: int | None, member_id: int) -> None:
    """The ``offered`` donations of the member's donor are cancelled; nobody is notified."""
    donor = donor_of_member(db, member_id)
    if donor is None:
        return
    offered = db.scalars(
        sa.select(Donation)
        .where(Donation.donor_id == donor.id, Donation.status == STATUS_OFFERED)
        .order_by(Donation.id)
    )
    for donation in offered:
        cancel_donation(
            db, now, actor_user_id, donation, CANCEL_REASON_MEMBER_DEACTIVATED, record_status=False
        )


def member_summary(db: Session, now: datetime.datetime, member_id: int) -> DonationSummaryOut:
    donor = donor_of_member(db, member_id)
    if donor is None:
        return DonationSummaryOut(open=0, copies_received=0, value_this_year=format_amount(ZERO), level=LEVEL_NONE)
    value = donor_year_value(db, donor.id, now.year)
    return DonationSummaryOut(
        open=count_open_donations(db, donor.id),
        copies_received=donor_copies_received(db, donor.id),
        value_this_year=format_amount(value),
        level=level_of(value),
    )
