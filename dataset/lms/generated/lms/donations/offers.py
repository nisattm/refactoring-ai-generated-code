"""Offers, changes, cancellation and reading of donations (LIB-DON-08 to LIB-DON-13, LIB-DON-45)."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, ValidationFailed, reference_not_found
from lms.core.timeutil import format_datetime
from lms.donations import donors, usage
from lms.donations.common import (
    amount_or_none,
    audit,
    branch_inactive,
    format_optional,
    get_or_404,
    invalid_status,
    iso_or_none,
)
from lms.donations.models import STATUS_ACCEPTED, STATUS_CANCELLED, STATUS_OFFERED, Donation, DonationItem, Donor
from lms.donations.rules import MIN_YEAR, OFFER_LIMIT, day_start
from lms.donations.schemas import DonationOut, ItemIn, ItemOut
from lms.members.models import Member

_CANCELLABLE_BY_MEMBER = (STATUS_OFFERED,)
_CANCELLABLE_BY_STAFF = (STATUS_OFFERED, STATUS_ACCEPTED)


def get_donation_or_404(db: Session, donation_id: int) -> Donation:
    return get_or_404(db, Donation, donation_id, "Donation", "donation")


def items_of(db: Session, donation_id: int) -> list[DonationItem]:
    return list(
        db.scalars(sa.select(DonationItem).where(DonationItem.donation_id == donation_id).order_by(DonationItem.id))
    )


def item_out(item: DonationItem) -> ItemOut:
    return ItemOut(
        id=item.id,
        title=item.title,
        author_text=item.author_text,
        isbn=item.isbn,
        publication_year=item.publication_year,
        condition=item.condition,
        quantity=item.quantity,
        decision=item.decision,
        decline_reason=item.decline_reason,
        book_id=item.book_id,
        accepted_quantity=item.accepted_quantity,
        estimated_value=amount_or_none(item.estimated_value),
        received_quantity=item.received_quantity,
    )


def to_out(db: Session, donation: Donation) -> DonationOut:
    items = items_of(db, donation.id)
    return DonationOut(
        id=donation.id,
        donor_id=donation.donor_id,
        branch_id=donation.branch_id,
        status=donation.status,
        note=donation.note,
        items=[item_out(i) for i in items],
        items_count=len(items),
        copies_offered=sum(i.quantity for i in items),
        offered_at=format_datetime(donation.offered_at),
        reviewed_at=format_optional(donation.reviewed_at),
        received_at=format_optional(donation.received_at),
        expected_by=iso_or_none(donation.expected_by),
        cancel_reason=donation.cancel_reason,
        receipt_no=donation.receipt_no,
    )


def _check_years(items: list[ItemIn], year: int) -> None:
    problems = [
        {
            "field": f"items.{index}.publication_year",
            "problem": f"publication_year must be between {MIN_YEAR} and {year}",
        }
        for index, item in enumerate(items)
        if item.publication_year > year
    ]
    if problems:
        raise ValidationFailed(problems)


def _add_items(db: Session, donation: Donation, items: list[ItemIn]) -> None:
    for item in items:
        db.add(
            DonationItem(
                donation_id=donation.id,
                title=item.title,
                author_text=item.author_text,
                isbn=item.isbn,
                publication_year=item.publication_year,
                condition=item.condition,
                quantity=item.quantity,
            )
        )
    db.flush()


def _item_summary(item: DonationItem | ItemIn) -> dict[str, Any]:
    return {
        "title": item.title,
        "author_text": item.author_text,
        "isbn": item.isbn,
        "publication_year": item.publication_year,
        "condition": item.condition,
        "quantity": item.quantity,
    }


# --- offers ---------------------------------------------------------------------------------


def _resolve_donor(
    db: Session, now: datetime.datetime, actor: User, member: Member | None, donor_id: int | None
) -> Donor:
    """The donor of an offer: the one addressed by staff, or the donor of the offering member (created if missing)."""
    if member is not None:
        return donors.member_donor(db, now, actor, member)
    assert donor_id is not None
    donor = db.get(Donor, donor_id)
    if donor is None:
        raise reference_not_found("donor_id", donor_id)
    return donor


def _check_offer_allowed(db: Session, branch: Branch, donor: Donor, member: Member | None) -> None:
    if not branch.is_active:
        raise branch_inactive(branch)
    if not donor.is_active:
        raise Conflict("The donor is inactive", code="DONOR_INACTIVE", details={"id": donor.id})
    if member is not None and member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if len(usage.open_donation_ids(db, donor.id)) >= OFFER_LIMIT:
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
    """LIB-DON-08 to LIB-DON-10. ``member`` is the offering member (LIB-DON-09), ``None`` for staff."""
    _check_years(items, now.year)
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    donor = _resolve_donor(db, now, actor, member, donor_id)
    _check_offer_allowed(db, branch, donor, member)
    donation = Donation(donor_id=donor.id, branch_id=branch.id, status=STATUS_OFFERED, note=note, offered_at=now)
    db.add(donation)
    db.flush()
    _add_items(db, donation, items)
    audit(
        db,
        now,
        actor.id,
        "donation_offered",
        "donation",
        donation.id,
        {
            "donor_id": donor.id,
            "branch_id": branch.id,
            "note": note,
            "items": [_item_summary(i) for i in items],
        },
    )
    return donation


def _apply_scalar_changes(donation: Donation, fields: dict[str, Any]) -> dict[str, Any]:
    """Applies ``branch_id`` and ``note``; returns the old and new value of each one that changed."""
    diff: dict[str, Any] = {}
    for name in ("branch_id", "note"):
        if name in fields and fields[name] != getattr(donation, name):
            diff[name] = {"old": getattr(donation, name), "new": fields[name]}
            setattr(donation, name, fields[name])
    return diff


def _replace_items(db: Session, donation: Donation, new_items: list[ItemIn]) -> dict[str, Any]:
    """Replaces all items of the donation; returns the old and new item summaries."""
    old_items = [_item_summary(i) for i in items_of(db, donation.id)]
    db.execute(sa.delete(DonationItem).where(DonationItem.donation_id == donation.id))
    _add_items(db, donation, new_items)
    return {"old": old_items, "new": [_item_summary(i) for i in new_items]}


def update_offer(
    db: Session, now: datetime.datetime, actor: User, donation: Donation, fields: dict[str, Any]
) -> Donation:
    """LIB-DON-11."""
    if "items" in fields:
        _check_years(fields["items"], now.year)
    if "branch_id" in fields:
        branch = db.get(Branch, fields["branch_id"])
        if branch is None:
            raise reference_not_found("branch_id", fields["branch_id"])
        if not branch.is_active:
            raise branch_inactive(branch)
    if donation.status != STATUS_OFFERED:
        raise invalid_status(donation, "change")
    diff = _apply_scalar_changes(donation, fields)
    if "items" in fields:
        diff["items"] = _replace_items(db, donation, fields["items"])
    audit(db, now, actor.id, "donation_updated", "donation", donation.id, diff)
    return donation


def cancel(db: Session, now: datetime.datetime, actor: User, donation: Donation, *, by_member: bool) -> Donation:
    """LIB-DON-12, LIB-DON-45."""
    allowed = _CANCELLABLE_BY_MEMBER if by_member else _CANCELLABLE_BY_STAFF
    if donation.status not in allowed:
        raise invalid_status(donation, "cancel")
    old = donation.status
    donation.status = STATUS_CANCELLED
    donation.cancel_reason = "donor_request" if by_member else "staff_request"
    audit(
        db,
        now,
        actor.id,
        "donation_cancelled",
        "donation",
        donation.id,
        {"status": {"old": old, "new": STATUS_CANCELLED}, "cancel_reason": donation.cancel_reason},
    )
    return donation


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
    conditions = []
    if status is not None:
        conditions.append(Donation.status == status)
    if donor_id is not None:
        conditions.append(Donation.donor_id == donor_id)
    if branch_id is not None:
        conditions.append(Donation.branch_id == branch_id)
    if first is not None:
        conditions.append(Donation.offered_at >= day_start(first))
    if last is not None and last < datetime.date.max:
        conditions.append(Donation.offered_at < day_start(last + datetime.timedelta(days=1)))
    if member_id is not None:
        conditions.append(Donation.donor_id.in_(sa.select(Donor.id).where(Donor.member_id == member_id)))
    return sa.select(Donation).where(*conditions).order_by(Donation.id.desc())


def is_own(db: Session, donation: Donation, member_id: int | None) -> bool:
    if member_id is None:
        return False
    donor = db.get(Donor, donation.donor_id)
    return donor is not None and donor.member_id == member_id
