"""Offers, changes, cancellation and reading of donations (LIB-DON-08 to LIB-DON-13, LIB-DON-45)."""

from __future__ import annotations

import datetime
from typing import Any, TypedDict

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, ValidationFailed, reference_not_found
from lms.core.timeutil import format_datetime
from lms.donations import donors, usage
from lms.donations.common import (
    copy_fields,
    donation_event,
    fmt_amount,
    fmt_date,
    fmt_dt,
    inactive_branch,
    invalid_status,
    not_found,
    record_cancellation,
    within_offered_range,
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

#: The statuses in which a donation can be cancelled, by the reason of the cancellation.
CANCELLABLE_STATUSES_BY_REASON = {
    CANCEL_REASON_DONOR: (STATUS_OFFERED,),
    CANCEL_REASON_STAFF: (STATUS_OFFERED, STATUS_ACCEPTED),
}

_COMPUTED_ITEM_FIELDS = ("estimated_value",)
_COMPUTED_DONATION_FIELDS = (
    "items",
    "items_count",
    "copies_offered",
    "offered_at",
    "reviewed_at",
    "received_at",
    "expected_by",
)


class ItemSummary(TypedDict):
    """The offered data of an item, as it is written to the audit log."""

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
    return DonationItemOut(
        **copy_fields(DonationItemOut, item, *_COMPUTED_ITEM_FIELDS),
        estimated_value=fmt_amount(item.estimated_value),
    )


def to_out(db: Session, donation: Donation) -> DonationOut:
    items = items_of(db, donation.id)
    return DonationOut(
        **copy_fields(DonationOut, donation, *_COMPUTED_DONATION_FIELDS),
        items=[item_out(i) for i in items],
        items_count=len(items),
        copies_offered=sum(i.quantity for i in items),
        offered_at=format_datetime(donation.offered_at),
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


def _new_item(donation_id: int, item: ItemIn) -> DonationItem:
    return DonationItem(
        donation_id=donation_id,
        title=item.title,
        author_text=item.author_text,
        isbn=item.isbn,
        publication_year=item.publication_year,
        condition=item.condition,
        quantity=item.quantity,
    )


def _add_items(db: Session, donation: Donation, items: list[ItemIn]) -> None:
    db.add_all(_new_item(donation.id, item) for item in items)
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
    """The donor of the offer: the member's own donor, or the donor that the staff names."""
    if member is not None:
        return donors.member_donor(db, now, actor, member)
    if donor_id is None:
        raise ValidationFailed.single("donor_id", "donor_id is required for librarians and admins")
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
    """LIB-DON-08 to LIB-DON-10. ``member`` is the offering member (LIB-DON-09), ``None`` for staff.

    The checks run in this order: years, branch exists, donor exists, branch active, donor active, member
    passive, offer limit."""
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
    donation_event(
        db,
        now,
        actor.id,
        "donation_offered",
        donation,
        {
            "donor_id": donor.id,
            "branch_id": branch.id,
            "note": note,
            "items": [_item_summary(i) for i in items],
        },
    )
    return donation


def _validate_update(db: Session, now: datetime.datetime, donation: Donation, fields: dict[str, Any]) -> None:
    """The checks of a change, in this order: years, branch, status."""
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
    """Apply the changed simple fields and the new items; returns the differences for the audit log."""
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
    """LIB-DON-11."""
    _validate_update(db, now, donation, fields)
    diff = _apply_update(db, donation, fields)
    donation_event(db, now, actor.id, "donation_updated", donation, diff)
    return donation


def cancel_for_reason(
    db: Session, now: datetime.datetime, actor: User, donation: Donation, *, reason: str
) -> Donation:
    """LIB-DON-12, LIB-DON-45. ``reason`` is the cancel reason; it decides which statuses can be cancelled."""
    if donation.status not in CANCELLABLE_STATUSES_BY_REASON[reason]:
        raise invalid_status(donation, "cancel")
    old = donation.status
    donation.mark_cancelled(reason)
    record_cancellation(db, now, actor.id, donation, old_status=old)
    return donation


def cancel(db: Session, now: datetime.datetime, actor: User, donation: Donation, *, by_member: bool) -> Donation:
    """LIB-DON-12, LIB-DON-45: the donor's own cancellation (``by_member``) or the cancellation by the staff."""
    reason = CANCEL_REASON_DONOR if by_member else CANCEL_REASON_STAFF
    return cancel_for_reason(db, now, actor, donation, reason=reason)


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
    """LIB-DON-13: newest first."""
    stmt = sa.select(Donation).order_by(Donation.id.desc())
    if status is not None:
        stmt = stmt.where(Donation.status == status)
    if donor_id is not None:
        stmt = stmt.where(Donation.donor_id == donor_id)
    if branch_id is not None:
        stmt = stmt.where(Donation.branch_id == branch_id)
    stmt = within_offered_range(stmt, first, last)
    if member_id is not None:
        stmt = stmt.where(Donation.donor_id.in_(sa.select(Donor.id).where(Donor.member_id == member_id)))
    return stmt


def is_own(db: Session, donation: Donation, member_id: int | None) -> bool:
    if member_id is None:
        return False
    stmt = sa.select(Donor.id).where(Donor.id == donation.donor_id, Donor.member_id == member_id)
    return db.scalar(stmt) is not None
