"""Donation reports (LIB-DON-43, LIB-DON-44)."""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.branches.models import Branch
from lms.core.money import ZERO, format_amount
from lms.donations import usage
from lms.donations.models import DECISION_ACCEPTED, DECISION_DECLINED, Donation, DonationItem, Donor, Receiving
from lms.donations.rules import day_start, level_of
from lms.donations.schemas import (
    DECLINE_REASONS,
    DeclinedOut,
    DonationReportOut,
    DonorReportOut,
)


@dataclass
class _BranchTotals:
    donations: int = 0
    copies_offered: int = 0
    copies_accepted: int = 0
    copies_received: int = 0
    value_received: Decimal = ZERO
    declined: dict[str, int] = field(default_factory=lambda: dict.fromkeys(DECLINE_REASONS, 0))


def _donations_by_branch(
    db: Session, first: datetime.date, last: datetime.date
) -> tuple[dict[int, str], dict[int, int]]:
    """The code of each branch and the branch of each donation offered in the range."""
    start = day_start(first)
    end = day_start(last + datetime.timedelta(days=1))
    rows = db.execute(
        sa.select(Donation.id, Donation.branch_id, Branch.code)
        .join(Branch, Branch.id == Donation.branch_id)
        .where(Donation.offered_at >= start, Donation.offered_at < end)
    ).all()
    codes = {branch_id: code for _, branch_id, code in rows}
    branch_of = {donation_id: branch_id for donation_id, branch_id, _ in rows}
    return codes, branch_of


def _accumulate_items(db: Session, branch_of: dict[int, int], totals: dict[int, _BranchTotals]) -> None:
    for item in db.scalars(sa.select(DonationItem).where(DonationItem.donation_id.in_(list(branch_of)))):
        branch = totals[branch_of[item.donation_id]]
        branch.copies_offered += item.quantity
        branch.copies_received += item.received_quantity
        if item.decision == DECISION_ACCEPTED:
            branch.copies_accepted += item.accepted_quantity or 0
        elif item.decision == DECISION_DECLINED and item.decline_reason in DECLINE_REASONS:
            branch.declined[item.decline_reason] += 1


def _accumulate_receivings(db: Session, branch_of: dict[int, int], totals: dict[int, _BranchTotals]) -> None:
    for donation_id, amount in db.execute(
        sa.select(Receiving.donation_id, Receiving.value).where(Receiving.donation_id.in_(list(branch_of)))
    ):
        totals[branch_of[donation_id]].value_received += amount


def donation_report(db: Session, first: datetime.date, last: datetime.date) -> list[DonationReportOut]:
    """LIB-DON-43: one row per branch with a donation offered in the range, ordered by branch code."""
    codes, branch_of = _donations_by_branch(db, first, last)
    totals = {branch_id: _BranchTotals() for branch_id in codes}
    for branch_id in branch_of.values():
        totals[branch_id].donations += 1
    _accumulate_items(db, branch_of, totals)
    _accumulate_receivings(db, branch_of, totals)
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
    """LIB-DON-44: the donors with a value in the year, by value descending, then name."""
    values = usage.year_values(db, year)
    if not values:
        return []
    copies = usage.year_copies(db, year)
    donors = db.scalars(sa.select(Donor).where(Donor.id.in_(list(values)))).all()
    donors = [d for d in donors if values[d.id] > ZERO]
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
