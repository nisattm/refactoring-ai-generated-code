"""Offers, changes, cancellation and reading of donations."""

from __future__ import annotations

import datetime
from typing import Any, TypedDict

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, ValidationFailed, reference_not_found
from lms.donations import donors, usage
from lms.donations.common import (
    build_out,
    cancel_donation,
    fmt_amount,
    fmt_date,
    fmt_dt,
    inactive_branch,
    invalid_status,
    not_found,
    offered_in_range,
)
from lms.donations.models import Donation, DonationItem, Donor
from lms.donations.rules import (
    CANCEL_REASON_DONOR,
    CANCEL_REASON_STAFF,
    MIN_PUBLICATION_YEAR,
    OFFER_LIMIT,
    STATUS_ACCEPTED,
    STATUS_OFFERED,
)
from lms.donations.schemas import DonationItemOut, DonationOut, ItemIn
from lms.members.models import Member

MIN_YEAR = MIN_PUBLICATION_YEAR  # the old name of the limit, which now lives in ``rules.py``

# The statuses in which a donation may be cancelled, by the reason (that is, by who cancels it).
CANCELLABLE_STATUSES_BY_REASON = {
    CANCEL_REASON_DONOR: (STATUS_OFFERED,),
    CANCEL_REASON_STAFF: (STATUS_OFFERED, STATUS_ACCEPTED),
}


class ItemSummary(TypedDict):
    title: str
    author_text: str
    isbn: str | None
    publication_year: int
    condition: str
    quantity: int


def get_donation_or_404(db: Session, donation_id: int) -> Donation:
    donation = db.get(Donation, donation_id)
    if donation is None:
        raise not_found("donation", donation_id)
    return donation


def items_of(db: Session, donation_id: int) -> list[DonationItem]:
    return list(
        db.scalars(sa.select(DonationItem).where(DonationItem.donation_id == donation_id).order_by(DonationItem.id))
    )


def item_out(item: DonationItem) -> DonationItemOut:
    return build_out(DonationItemOut, item, estimated_value=fmt_amount(item.estimated_value))


def to_out(db: Session, donation: Donation) -> DonationOut:
    items = items_of(db, donation.id)
    return build_out(
        DonationOut,
        donation,
        items=[item_out(i) for i in items],
        items_count=len(items),
        copies_offered=sum(i.quantity for i in items),
        offered_at=fmt_dt(donation.offered_at),
        reviewed_at=fmt_dt(donation.reviewed_at),
        received_at=fmt_dt(donation.received_at),
        expected_by=fmt_date(donation.expected_by),
    )


def _check_years(items: list[ItemIn], year: int) -> None:
    problems = [
        {
            "field": f"items.{index}.publication_year",
            "problem": f"publication_year must be between {MIN_PUBLICATION_YEAR} and {year}",
        }
        for index, item in enumerate(items)
        if item.publication_year > year
    ]
    if problems:
        raise ValidationFailed(problems)


def _add_items(db: Session, donation: Donation, items: list[ItemIn]) -> None:
    db.add_all(DonationItem.from_input(donation.id, item) for item in items)
    db.flush()


def _item_summary(item: DonationItem | ItemIn) -> ItemSummary:
    return ItemSummary(
        title=item.title,
        author_text=item.author_text,
        isbn=item.isbn,
        publication_year=item.publication_year,
        condition=item.condition,
        quantity=item.quantity,
    )


# --- offers ---------------------------------------------------------------------------------


def _resolve_donor(
    db: Session, now: datetime.datetime, actor: User, member: Member | None, donor_id: int | None
) -> Donor:
    """The donor of the offer: the member's own donor, or for staff the donor with the given id."""
    if member is not None:
        return donors.member_donor(db, now, actor, member)
    if donor_id is None:
        raise ValidationFailed.single("donor_id", "donor_id is required when staff offers a donation")
    donor = db.get(Donor, donor_id)
    if donor is None:
        raise reference_not_found("donor_id", donor_id)
    return donor


def _require_can_offer(db: Session, branch: Branch, donor: Donor, member: Member | None) -> None:
    if not branch.is_active:
        raise inactive_branch(branch, "branch_id")
    if not donor.is_active:
        raise Conflict("The donor is inactive", code="DONOR_INACTIVE", details={"id": donor.id})
    if member is not None and member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if usage.count_open_donations(db, donor.id) >= OFFER_LIMIT:
        raise Conflict(
            "The donor has too many open donations", code="DONOR_OFFER_LIMIT", details={"limit": OFFER_LIMIT}
        )


def _donation_event(
    db: Session, now: datetime.datetime, actor: User, donation: Donation, items: list[ItemIn]
) -> None:
    record(
        db,
        at=now,
        event="donation_offered",
        actor_user_id=actor.id,
        entity_type="donation",
        entity_id=donation.id,
        details={
            "donor_id": donation.donor_id,
            "branch_id": donation.branch_id,
            "note": donation.note,
            "items": [_item_summary(i) for i in items],
        },
    )


def offer(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    member: Member | None,
    donor_id: int | None,
    branch_id: int,
    note: str,
    items: list[ItemIn],
) -> Donation:
    """``member`` is the offering member, ``None`` for staff (who name the donor with ``donor_id``)."""
    _check_years(items, now.year)
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    donor = _resolve_donor(db, now, actor, member, donor_id)
    _require_can_offer(db, branch, donor, member)
    donation = Donation(donor_id=donor.id, branch_id=branch.id, status=STATUS_OFFERED, note=note, offered_at=now)
    db.add(donation)
    db.flush()
    _add_items(db, donation, items)
    _donation_event(db, now, actor, donation, items)
    return donation


def _validate_update(db: Session, now: datetime.datetime, donation: Donation, fields: dict[str, Any]) -> None:
    if "items" in fields:
        _check_years(fields["items"], now.year)
    if "branch_id" in fields:
        branch = db.get(Branch, fields["branch_id"])
        if branch is None:
            raise reference_not_found("branch_id", fields["branch_id"])
        if not branch.is_active:
            raise inactive_branch(branch, "branch_id")
    if donation.status != STATUS_OFFERED:
        raise invalid_status(donation, "change")


def _apply_update(db: Session, donation: Donation, fields: dict[str, Any]) -> dict[str, Any]:
    """Apply the fields to the donation and its items; returns the old and new values of what changed."""
    diff: dict[str, Any] = {}
    for name in ("branch_id", "note"):
        if name in fields and fields[name] != getattr(donation, name):
            diff[name] = {"old": getattr(donation, name), "new": fields[name]}
            setattr(donation, name, fields[name])
    if "items" in fields:
        old_items = [_item_summary(i) for i in items_of(db, donation.id)]
        db.execute(sa.delete(DonationItem).where(DonationItem.donation_id == donation.id))
        _add_items(db, donation, fields["items"])
        diff["items"] = {"old": old_items, "new": [_item_summary(i) for i in fields["items"]]}
    return diff


def update_offer(
    db: Session, now: datetime.datetime, actor: User, donation: Donation, fields: dict[str, Any]
) -> Donation:
    _validate_update(db, now, donation, fields)
    diff = _apply_update(db, donation, fields)
    record(
        db,
        at=now,
        event="donation_updated",
        actor_user_id=actor.id,
        entity_type="donation",
        entity_id=donation.id,
        details=diff,
    )
    return donation


def cancel_with_reason(
    db: Session, now: datetime.datetime, actor: User, donation: Donation, reason: str
) -> Donation:
    """Cancel the donation; ``reason`` says who cancels and so in which statuses it is allowed."""
    if donation.status not in CANCELLABLE_STATUSES_BY_REASON[reason]:
        raise invalid_status(donation, "cancel")
    cancel_donation(db, now, actor.id, donation, reason, record_status=True)
    return donation


def cancel(db: Session, now: datetime.datetime, actor: User, donation: Donation, *, by_member: bool) -> Donation:
    reason = CANCEL_REASON_DONOR if by_member else CANCEL_REASON_STAFF
    return cancel_with_reason(db, now, actor, donation, reason)


# --- reading ----------------------------------------------------------------------------------


def list_stmt(
    *,
    status: str | None = None,
    donor_id: int | None = None,
    branch_id: int | None = None,
    first: datetime.date | None = None,
    last: datetime.date | None = None,
    member_id: int | None = None,
) -> sa.Select[tuple[Donation]]:
    """Newest first."""
    stmt = sa.select(Donation).order_by(Donation.id.desc()).where(*offered_in_range(first, last))
    if status is not None:
        stmt = stmt.where(Donation.status == status)
    if donor_id is not None:
        stmt = stmt.where(Donation.donor_id == donor_id)
    if branch_id is not None:
        stmt = stmt.where(Donation.branch_id == branch_id)
    if member_id is not None:
        stmt = stmt.where(Donation.donor_id.in_(sa.select(Donor.id).where(Donor.member_id == member_id)))
    return stmt


def is_own(db: Session, donation: Donation, member_id: int | None) -> bool:
    if member_id is None:
        return False
    stmt = sa.select(Donor.id).where(Donor.id == donation.donor_id, Donor.member_id == member_id)
    return db.scalar(stmt) is not None
