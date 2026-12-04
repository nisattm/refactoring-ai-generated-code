"""Donation reports."""

from __future__ import annotations

import dataclasses
import datetime
from collections import Counter, defaultdict
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.money import ZERO, format_amount
from lms.donations import usage
from lms.donations.common import offered_in_range
from lms.donations.models import Donation, DonationItem, Donor, Receiving
from lms.donations.rules import DECISION_ACCEPTED, DECISION_DECLINED, DECLINE_REASONS, level_of
from lms.donations.schemas import (
    DeclinedOut,
    DonationReportOut,
    DonorReportOut,
)


@dataclasses.dataclass
class BranchTotals:
    """The figures of one branch in the donation report."""

    donations: int = 0
    copies_offered: int = 0
    copies_accepted: int = 0
    copies_received: int = 0
    value_received: Decimal = ZERO
    declined: dict[str, int] = dataclasses.field(default_factory=lambda: dict.fromkeys(DECLINE_REASONS, 0))


def _donations_in_range(
    db: Session, first: datetime.date, last: datetime.date
) -> tuple[dict[int, int], dict[int, str]]:
    """The donations offered in the range: the branch of each donation id, and the code of each branch."""
    rows = db.execute(
        sa.select(Donation.id, Donation.branch_id, Branch.code)
        .join(Branch, Branch.id == Donation.branch_id)
        .where(*offered_in_range(first, last))
    ).all()
    branch_of = {donation_id: branch_id for donation_id, branch_id, _ in rows}
    codes = {branch_id: code for _, branch_id, code in rows}
    return branch_of, codes


def _item_totals(db: Session, branch_of: dict[int, int], totals: dict[int, BranchTotals]) -> None:
    """Add the copies and the decline reasons of the items of the donations to the totals of their branch."""
    for item in db.scalars(sa.select(DonationItem).where(DonationItem.donation_id.in_(list(branch_of)))):
        branch_totals = totals[branch_of[item.donation_id]]
        branch_totals.copies_offered += item.quantity
        branch_totals.copies_received += item.received_quantity
        if item.decision == DECISION_ACCEPTED:
            branch_totals.copies_accepted += item.accepted_quantity or 0
        elif item.decision == DECISION_DECLINED and item.decline_reason in DECLINE_REASONS:
            branch_totals.declined[item.decline_reason] += 1


def _receiving_values(db: Session, branch_of: dict[int, int], totals: dict[int, BranchTotals]) -> None:
    """Add the value of the receivings of the donations to the totals of their branch."""
    stmt = sa.select(Receiving.donation_id, Receiving.value).where(Receiving.donation_id.in_(list(branch_of)))
    for donation_id, amount in db.execute(stmt):
        totals[branch_of[donation_id]].value_received += amount


def donation_report(db: Session, first: datetime.date, last: datetime.date) -> list[DonationReportOut]:
    """One row per branch with a donation offered in the range, ordered by branch code."""
    branch_of, codes = _donations_in_range(db, first, last)
    totals: dict[int, BranchTotals] = defaultdict(BranchTotals)
    for branch_id, count in Counter(branch_of.values()).items():
        totals[branch_id].donations = count
    _item_totals(db, branch_of, totals)
    _receiving_values(db, branch_of, totals)
    return [
        DonationReportOut(
            branch_id=branch_id,
            donations=totals[branch_id].donations,
            copies_offered=totals[branch_id].copies_offered,
            copies_accepted=totals[branch_id].copies_accepted,
            copies_received=totals[branch_id].copies_received,
            value_received=format_amount(totals[branch_id].value_received),
            declined=DeclinedOut(**totals[branch_id].declined),
        )
        for branch_id in sorted(codes, key=lambda b: (codes[b], b))
    ]


def donor_report(db: Session, year: int) -> list[DonorReportOut]:
    """The donors with a value in the year, by value descending, then name."""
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
