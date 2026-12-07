"""Receiving, receipts, expiry and recognition levels (LIB-DON-19 to LIB-DON-33)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal
from typing import NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book, Copy
from lms.catalog.service import add_copy
from lms.core.errors import Conflict, NotFound
from lms.core.money import ZERO, format_amount
from lms.donations import offers, usage
from lms.donations.common import audit, branch_inactive, invalid_status, iso_or_none, notify_donor
from lms.donations.models import (
    DECISION_ACCEPTED,
    PENDING_RECEIVE_STATUSES,
    STATUS_EXPIRED,
    STATUS_PARTIALLY_RECEIVED,
    STATUS_RECEIVED,
    Donation,
    DonationItem,
    Donor,
    Receiving,
)
from lms.donations.rules import LEVEL_RANK, level_of
from lms.donations.schemas import (
    ReceiptDonorOut,
    ReceiptLineOut,
    ReceiptOut,
    ReceiveItemIn,
)


class _Created(NamedTuple):
    copies: int
    value: Decimal
    created: list[dict[str, object]]


def _next_receipt_no(db: Session, year: int) -> str:
    prefix = f"DN-{year}-"
    count = db.scalar(sa.select(sa.func.count()).select_from(Donation).where(Donation.receipt_no.like(f"{prefix}%")))
    return f"{prefix}{(count or 0) + 1:04d}"


def _check_quantities(items: dict[int, DonationItem], entries: list[ReceiveItemIn]) -> None:
    for entry in entries:
        item = items[entry.item_id]
        if item.decision != DECISION_ACCEPTED:
            raise Conflict(f"Item {item.id} is not accepted", code="ITEM_NOT_ACCEPTED", details={"item_id": item.id})
    for entry in entries:
        item = items[entry.item_id]
        assert item.accepted_quantity is not None
        if item.received_quantity + len(entry.barcodes) > item.accepted_quantity:
            raise Conflict(
                f"Item {item.id} would receive more than the accepted quantity",
                code="RECEIVE_EXCEEDS_ACCEPTED",
                details={
                    "item_id": item.id,
                    "accepted_quantity": item.accepted_quantity,
                    "received_quantity": item.received_quantity,
                    "requested": len(entry.barcodes),
                },
            )


def _check_barcodes(db: Session, entries: list[ReceiveItemIn]) -> None:
    barcodes = [b for entry in entries for b in entry.barcodes]
    if len(set(barcodes)) != len(barcodes):
        raise Conflict("A barcode is repeated in the request", details={"field": "barcodes"})
    stored = db.scalars(sa.select(Copy.barcode).where(Copy.barcode.in_(barcodes))).first()
    if stored is not None:
        raise Conflict("A copy with this barcode already exists", details={"field": "barcodes", "value": stored})


def _check_entries(
    db: Session, donation: Donation, items: dict[int, DonationItem], entries: list[ReceiveItemIn]
) -> None:
    """The checks of a receipt, in the order that decides the error."""
    for index, entry in enumerate(entries):
        if entry.item_id not in items:
            raise NotFound(
                f"item_id {entry.item_id} is not an item of this donation",
                details={"field": f"items.{index}.item_id", "id": entry.item_id},
            )
    branch = db.get(Branch, donation.branch_id)
    assert branch is not None
    if not branch.is_active:  # LIB-BR-04
        raise branch_inactive(branch)
    if donation.status not in PENDING_RECEIVE_STATUSES:
        raise invalid_status(donation, "receive")
    _check_quantities(items, entries)
    _check_barcodes(db, entries)


def _create_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    donation: Donation,
    items: dict[int, DonationItem],
    entries: list[ReceiveItemIn],
) -> _Created:
    today = now.date()
    copies_total = 0
    value_total = ZERO
    created: list[dict[str, object]] = []
    for entry in entries:
        item = items[entry.item_id]
        assert item.estimated_value is not None
        book = db.get(Book, item.book_id)
        assert book is not None
        for barcode in entry.barcodes:
            copy = add_copy(
                db,
                now,
                actor,
                book,
                barcode=barcode,
                home_branch_id=donation.branch_id,
                price=item.estimated_value,
                acquired_on=today,
                shelf_location=None,
                holidays=holidays,
                donation_id=donation.id,
            )
            created.append({"item_id": item.id, "copy_id": copy.id, "barcode": barcode})
        count = len(entry.barcodes)
        value = item.estimated_value * count
        item.received_quantity += count
        db.add(Receiving(donation_id=donation.id, item_id=item.id, copies=count, value=value, received_on=today))
        copies_total += count
        value_total += value
    db.flush()
    return _Created(copies_total, value_total, created)


def _finish_receipt(db: Session, now: datetime.datetime, donation: Donation, items: dict[int, DonationItem]) -> str:
    """Sets the receipt time, the receipt number and the new status; returns the old status."""
    donation.received_at = now
    if donation.receipt_no is None:
        donation.receipt_no = _next_receipt_no(db, now.date().year)
    old = donation.status
    done = all(i.received_quantity == i.accepted_quantity for i in items.values() if i.decision == DECISION_ACCEPTED)
    donation.status = STATUS_RECEIVED if done else STATUS_PARTIALLY_RECEIVED
    return old


def _notify_received(
    db: Session,
    now: datetime.datetime,
    donor: Donor,
    donation: Donation,
    copies_total: int,
    level_before: str,
) -> None:
    if donor.member_id is None:
        return
    notify_donor(
        db,
        now,
        donor,
        "donation_received",
        f"Your donation {donation.id}: {copies_total} copy(ies) received. Thank you!",
        donation.id,
    )
    year = now.date().year
    level_after = level_of(usage.donor_year_value(db, donor.id, year))
    if LEVEL_RANK[level_after] > LEVEL_RANK[level_before]:
        notify_donor(
            db,
            now,
            donor,
            "donor_level_reached",
            f"Thank you! You reached the {level_after} donor level for {year}.",
            donation.id,
        )


def receive(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    donation: Donation,
    entries: list[ReceiveItemIn],
) -> Donation:
    """LIB-DON-19 to LIB-DON-22, LIB-DON-28, LIB-DON-33."""
    items = {i.id: i for i in offers.items_of(db, donation.id)}
    _check_entries(db, donation, items, entries)

    donor = db.get(Donor, donation.donor_id)
    assert donor is not None
    level_before = level_of(usage.donor_year_value(db, donor.id, now.date().year))
    received = _create_copies(db, now, actor, holidays, donation, items, entries)
    old_status = _finish_receipt(db, now, donation, items)
    audit(
        db,
        now,
        actor.id,
        "donation_received",
        "donation",
        donation.id,
        {
            "copies": received.created,
            "value": format_amount(received.value),
            "status": {"old": old_status, "new": donation.status},
            "receipt_no": donation.receipt_no,
        },
    )
    _notify_received(db, now, donor, donation, received.copies, level_before)
    return donation


def receipt(db: Session, donation: Donation) -> ReceiptOut:
    """LIB-DON-29."""
    receivings = list(
        db.scalars(sa.select(Receiving).where(Receiving.donation_id == donation.id).order_by(Receiving.id))
    )
    if not receivings:
        raise Conflict(
            "The donation has no received copies", code="RECEIPT_NOT_AVAILABLE", details={"id": donation.id}
        )
    donor = db.get(Donor, donation.donor_id)
    assert donor is not None
    lines: list[ReceiptLineOut] = []
    for item in offers.items_of(db, donation.id):
        mine = [r for r in receivings if r.item_id == item.id]
        if not mine:
            continue
        assert item.estimated_value is not None
        lines.append(
            ReceiptLineOut(
                item_id=item.id,
                title=item.title,
                copies=sum(r.copies for r in mine),
                value_per_copy=format_amount(item.estimated_value),
                value=format_amount(sum((r.value for r in mine), ZERO)),
            )
        )
    days = [r.received_on for r in receivings]
    return ReceiptOut(
        receipt_no=donation.receipt_no,
        donor=ReceiptDonorOut(id=donor.id, name=donor.name, kind=donor.kind),
        branch_id=donation.branch_id,
        first_received_on=iso_or_none(min(days)),
        last_received_on=iso_or_none(max(days)),
        lines=lines,
        total_copies=sum(r.copies for r in receivings),
        total_value=format_amount(sum((r.value for r in receivings), ZERO)),
    )


def _expiry_message(donation: Donation) -> str:
    deadline = iso_or_none(donation.expected_by) or "the expected date"
    return f"Your donation {donation.id} expired because it was not received by {deadline}."


def process(db: Session, now: datetime.datetime, actor: User) -> int:
    """LIB-DON-27."""
    late = db.scalars(
        sa.select(Donation)
        .where(Donation.status.in_(PENDING_RECEIVE_STATUSES), Donation.expected_by < now.date())
        .order_by(Donation.id)
    ).all()
    for donation in late:
        donation.status = STATUS_EXPIRED
        donor = db.get(Donor, donation.donor_id)
        if donor is not None:
            notify_donor(db, now, donor, "donation_expired", _expiry_message(donation), donation.id)
    audit(
        db,
        now,
        actor.id,
        "donations_processed",
        "donation",
        None,
        {"expired": len(late), "donation_ids": [d.id for d in late]},
    )
    return len(late)
