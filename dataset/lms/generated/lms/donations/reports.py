"""Donation reports (LIB-DON-43, LIB-DON-44)."""

from __future__ import annotations

import datetime
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.money import ZERO, format_amount
from lms.donations import usage
from lms.donations.common import within_offered_range
from lms.donations.models import Donation, DonationItem, Donor, Receiving
from lms.donations.rules import DECISION_ACCEPTED, DECISION_DECLINED, DECLINE_REASONS, level_of
from lms.donations.schemas import DeclinedOut, DonationReportOut, DonorReportOut


@dataclass
class BranchTotals:
    """The item figures of the donations of one branch."""

    copies_offered: int = 0
    copies_accepted: int = 0
    copies_received: int = 0
    declined: dict[str, int] = field(default_factory=lambda: dict.fromkeys(DECLINE_REASONS, 0))


def _donations_in_range(
    db: Session, first: datetime.date, last: datetime.date
) -> tuple[dict[int, int], dict[int, str]]:
    """The donations offered in the range: the branch of each donation id, and the code of each branch."""
    stmt = within_offered_range(
        sa.select(Donation.id, Donation.branch_id, Branch.code).join(Branch, Branch.id == Donation.branch_id),
        first,
        last,
    )
    rows = db.execute(stmt).all()
    branch_of = {donation_id: branch_id for donation_id, branch_id, _ in rows}
    codes = {branch_id: code for _, branch_id, code in rows}
    return branch_of, codes


def _item_totals(db: Session, branch_of: dict[int, int]) -> dict[int, BranchTotals]:
    """The copies and the declined items per branch."""
    totals: dict[int, BranchTotals] = defaultdict(BranchTotals)
    for item in db.scalars(sa.select(DonationItem).where(DonationItem.donation_id.in_(list(branch_of)))):
        branch = totals[branch_of[item.donation_id]]
        branch.copies_offered += item.quantity
        branch.copies_received += item.received_quantity
        if item.decision == DECISION_ACCEPTED:
            branch.copies_accepted += item.accepted_quantity or 0
        elif item.decision == DECISION_DECLINED and item.decline_reason in DECLINE_REASONS:
            branch.declined[item.decline_reason] += 1
    return totals


def _receiving_values(db: Session, branch_of: dict[int, int]) -> dict[int, Decimal]:
    """The value of the receivings per branch."""
    values: dict[int, Decimal] = defaultdict(lambda: ZERO)
    stmt = (
        sa.select(Receiving.donation_id, sa.func.sum(Receiving.value))
        .where(Receiving.donation_id.in_(list(branch_of)))
        .group_by(Receiving.donation_id)
    )
    for donation_id, amount in db.execute(stmt):
        values[branch_of[donation_id]] += amount
    return values


def donation_report(db: Session, first: datetime.date, last: datetime.date) -> list[DonationReportOut]:
    """LIB-DON-43: one row per branch with a donation offered in the range, ordered by branch code."""
    branch_of, codes = _donations_in_range(db, first, last)
    donations = Counter(branch_of.values())
    totals = _item_totals(db, branch_of)
    values = _receiving_values(db, branch_of)
    return [
        DonationReportOut(
            branch_id=branch_id,
            donations=donations[branch_id],
            copies_offered=totals[branch_id].copies_offered,
            copies_accepted=totals[branch_id].copies_accepted,
            copies_received=totals[branch_id].copies_received,
            value_received=format_amount(values[branch_id]),
            declined=DeclinedOut(**totals[branch_id].declined),
        )
        for branch_id in sorted(codes, key=lambda b: (codes[b], b))
    ]


def donor_report(db: Session, year: int) -> list[DonorReportOut]:
    """LIB-DON-44: the donors with a value in the year, by value descending, then name."""
    values = {donor_id: value for donor_id, value in usage.year_values(db, year).items() if value > ZERO}
    if not values:
        return []
    copies = usage.year_copies(db, year)
    donors = db.scalars(sa.select(Donor).where(Donor.id.in_(list(values)))).all()
    donors.sort(key=lambda d: (-values[d.id], d.name_key, d.id))
    return [
        DonorReportOut(
            donor_id=d.id,
            name=d.name,
            kind=d.kind,
            value=format_amount(values[d.id]),
            level=level_of(values[d.id]),
            copies=copies.get(d.id, 0),
        )
        for d in donors
    ]
