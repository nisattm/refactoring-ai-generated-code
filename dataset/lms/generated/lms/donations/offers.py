"""Offers, changes, cancellation and reading of donations (LIB-DON-08 to LIB-DON-13, LIB-DON-45)."""

from __future__ import annotations

import datetime
from typing import Any, TypedDict

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.errors import Conflict, ValidationFailed, reference_not_found
from lms.core.timeutil import format_datetime
from lms.donations import donors, usage
from lms.donations.common import (
    cancel_donation,
    fmt_amount,
    fmt_date,
    fmt_dt,
    inactive_branch,
    invalid_status,
    not_found,
    out_model,
)
from lms.donations.models import Donation, DonationItem, Donor
from lms.donations.rules import (
    CANCEL_REASON_DONOR,
    CANCEL_REASON_STAFF,
    CANCELLABLE_STATUSES_BY_REASON,
    MIN_PUBLICATION_YEAR,
    OFFER_LIMIT,
    STATUS_OFFERED,
    local_day_range,
)
from lms.donations.schemas import DonationItemOut, DonationOut, ItemIn
from lms.members.models import Member

# The lower limit of the publication year; it lives in rules.py and is kept here for the importers of this name.
MIN_YEAR = MIN_PUBLICATION_YEAR


class ItemSummary(TypedDict):
    """The fields of an offered item that the audit log keeps."""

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
    return out_model(DonationItemOut, item, estimated_value=fmt_amount(item.estimated_value))


def to_out(db: Session, donation: Donation) -> DonationOut:
    items = items_of(db, donation.id)
    return out_model(
        DonationOut,
        donation,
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
    for item in items:
        db.add(_new_item(donation.id, item))
    db.flush()


def _item_summary(item: DonationItem | ItemIn) -> ItemSummary:
    return {
        "title": item.title,
        "author_text": item.author_text,
        "isbn": item.isbn,
        "publication_year": item.publication_year,
        "condition": item.condition,
        "quantity": item.quantity,
    }


# --- offers ---------------------------------------------------------------------------------


def _staff_donor(db: Session, donor_id: int) -> Donor:
    donor = db.get(Donor, donor_id)
    if donor is None:
        raise reference_not_found("donor_id", donor_id)
    return donor


def _resolve_donor(
    db: Session, now: datetime.datetime, actor: User, member: Member | None, donor_id: int | None
) -> Donor:
    """The donor of the offer: the donor of the offering member, or the donor that the staff named."""
    if member is not None:
        return donors.member_donor(db, now, actor, member)
    if donor_id is None:
        raise ValueError("an offer of the staff needs a donor_id")
    return _staff_donor(db, donor_id)


def _require_can_offer(db: Session, branch: Branch, donor: Donor, member: Member | None) -> None:
    """The branch and the donor are active, the member is not passive and the offer limit is not reached."""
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
    """LIB-DON-08 to LIB-DON-10. ``member`` is the offering member (LIB-DON-09), ``None`` for staff.

    The order of the checks decides the error: years, branch exists, donor exists, branch active, donor active,
    member passive, offer limit."""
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
    """Apply the fields and return the differences (old and new values) for the audit log."""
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


def cancel_for_reason(
    db: Session, now: datetime.datetime, actor: User, donation: Donation, reason: str
) -> Donation:
    """LIB-DON-12, LIB-DON-45. The reason (``CANCEL_REASON_DONOR`` or ``CANCEL_REASON_STAFF``) decides from which
    statuses the donation can be cancelled."""
    if donation.status not in CANCELLABLE_STATUSES_BY_REASON[reason]:
        raise invalid_status(donation, "cancel")
    cancel_donation(db, now, actor.id, donation, reason, log_status=True)
    return donation


def cancel(db: Session, now: datetime.datetime, actor: User, donation: Donation, *, by_member: bool) -> Donation:
    """LIB-DON-12, LIB-DON-45: the cancellation by the donor (``by_member``) or by the staff."""
    reason = CANCEL_REASON_DONOR if by_member else CANCEL_REASON_STAFF
    return cancel_for_reason(db, now, actor, donation, reason)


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
    start, end = local_day_range(first, last)
    if start is not None:
        stmt = stmt.where(Donation.offered_at >= start)
    if end is not None:
        stmt = stmt.where(Donation.offered_at < end)
    if member_id is not None:
        stmt = stmt.where(Donation.donor_id.in_(sa.select(Donor.id).where(Donor.member_id == member_id)))
    return stmt


def is_own(db: Session, donation: Donation, member_id: int | None) -> bool:
    if member_id is None:
        return False
    stmt = sa.select(Donor.id).where(Donor.id == donation.donor_id, Donor.member_id == member_id)
    return db.scalar(stmt) is not None
