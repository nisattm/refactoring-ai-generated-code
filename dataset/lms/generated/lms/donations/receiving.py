"""Receiving, receipts, expiry and recognition levels (LIB-DON-19 to LIB-DON-33)."""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Container
from decimal import Decimal
from typing import NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book, Copy
from lms.catalog.service import add_copy
from lms.core.errors import Conflict, NotFound
from lms.core.money import ZERO, format_amount
from lms.donations import offers, usage
from lms.donations.common import fmt_date, inactive_branch, invalid_status, required
from lms.donations.models import Donation, DonationItem, Donor, Receiving
from lms.donations.notify import notify_donor
from lms.donations.rules import (
    DECISION_ACCEPTED,
    STATUS_EXPIRED,
    STATUS_PARTIALLY_RECEIVED,
    STATUS_RECEIVED,
    Level,
    date_range,
    level_of,
    reached_higher_level,
)
from lms.donations.schemas import (
    ReceiptDonorOut,
    ReceiptLineOut,
    ReceiptOut,
    ReceiveItemIn,
)


def _next_receipt_no(db: Session, year: int) -> str:
    """The next receipt number of the year, ``DN-<year>-<nnnn>``.

    The sequence is the count of the receipt numbers that already exist for the year plus one. This relies on
    receipt numbers never being removed or changed."""
    prefix = f"DN-{year}-"
    count = db.scalar(
        sa.select(sa.func.count()).select_from(Donation).where(Donation.receipt_no.like(f"{prefix}%"))
    )
    return f"{prefix}{(count or 0) + 1:04d}"


def _check_entries(
    db: Session, donation: Donation, items: dict[int, DonationItem], entries: list[ReceiveItemIn]
) -> None:
    """The checks of a receiving, in this order: unknown item, branch active, status, item not accepted, more than
    accepted, barcode repeated, barcode used."""
    for index, entry in enumerate(entries):
        if entry.item_id not in items:
            raise NotFound(
                f"item_id {entry.item_id} is not an item of this donation",
                details={"field": f"items.{index}.item_id", "id": entry.item_id},
            )
    branch = required(db.get(Branch, donation.branch_id), f"branch {donation.branch_id} of donation {donation.id}")
    if not branch.is_active:  # LIB-BR-04
        raise inactive_branch(branch, "branch_id")
    if not donation.is_pending_receive:
        raise invalid_status(donation, "receive")
    for entry in entries:
        item = items[entry.item_id]
        if item.decision != DECISION_ACCEPTED:
            raise Conflict(f"Item {item.id} is not accepted", code="ITEM_NOT_ACCEPTED", details={"item_id": item.id})
    for entry in entries:
        item = items[entry.item_id]
        accepted_quantity = required(item.accepted_quantity, f"accepted_quantity of item {item.id}")
        if item.received_quantity + len(entry.barcodes) > accepted_quantity:
            raise Conflict(
                f"Item {item.id} would receive more than the accepted quantity",
                code="RECEIVE_EXCEEDS_ACCEPTED",
                details={
                    "item_id": item.id,
                    "accepted_quantity": accepted_quantity,
                    "received_quantity": item.received_quantity,
                    "requested": len(entry.barcodes),
                },
            )
    barcodes = [b for entry in entries for b in entry.barcodes]
    if len(set(barcodes)) != len(barcodes):
        raise Conflict("A barcode is repeated in the request", details={"field": "barcodes"})
    stored = db.scalars(sa.select(Copy.barcode).where(Copy.barcode.in_(barcodes))).first()
    if stored is not None:
        raise Conflict("A copy with this barcode already exists", details={"field": "barcodes", "value": stored})


class _Created(NamedTuple):
    copies: list[dict[str, object]]
    copies_total: int
    value_total: Decimal


def _create_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    donation: Donation,
    entries: list[ReceiveItemIn],
    items: dict[int, DonationItem],
) -> _Created:
    """Add the copies of the entries to the catalog and write a ``Receiving`` row for each entry."""
    today = now.date()
    created: list[dict[str, object]] = []
    copies_total = 0
    value_total = ZERO
    for entry in entries:
        item = items[entry.item_id]
        unit_value = required(item.estimated_value, f"estimated_value of item {item.id}")
        book = required(db.get(Book, item.book_id), f"book {item.book_id} of item {item.id}")
        for barcode in entry.barcodes:
            copy = add_copy(
                db,
                now,
                actor,
                book,
                barcode=barcode,
                home_branch_id=donation.branch_id,
                price=unit_value,
                acquired_on=today,
                shelf_location=None,
                holidays=holidays,
                donation_id=donation.id,
            )
            created.append({"item_id": item.id, "copy_id": copy.id, "barcode": barcode})
        count = len(entry.barcodes)
        value = unit_value * count
        item.received_quantity += count
        db.add(Receiving(donation_id=donation.id, item_id=item.id, copies=count, value=value, received_on=today))
        copies_total += count
        value_total += value
    db.flush()
    return _Created(created, copies_total, value_total)


def _finish_receiving(
    db: Session,
    now: datetime.datetime,
    actor: User,
    donation: Donation,
    items: dict[int, DonationItem],
    received: _Created,
) -> None:
    """Set the status and the receipt number of the donation and write the audit entry."""
    donation.received_at = now
    if donation.receipt_no is None:
        donation.receipt_no = _next_receipt_no(db, now.year)
    old = donation.status
    done = all(i.received_quantity == i.accepted_quantity for i in items.values() if i.decision == DECISION_ACCEPTED)
    donation.status = STATUS_RECEIVED if done else STATUS_PARTIALLY_RECEIVED
    record(
        db,
        at=now,
        event="donation_received",
        actor_user_id=actor.id,
        entity_type="donation",
        entity_id=donation.id,
        details={
            "copies": received.copies,
            "value": format_amount(received.value_total),
            "status": {"old": old, "new": donation.status},
            "receipt_no": donation.receipt_no,
        },
    )


def _received_text(donation: Donation, copies: int) -> str:
    return f"Your donation {donation.id}: {copies} copy(ies) received. Thank you!"


def _level_text(level: Level, year: int) -> str:
    return f"Thank you! You reached the {level} donor level for {year}."


def _expired_text(donation: Donation) -> str:
    expected_by = fmt_date(donation.expected_by) or "the expected date"
    return f"Your donation {donation.id} expired because it was not received by {expected_by}."


def _notify_received(
    db: Session, now: datetime.datetime, donor: Donor, donation: Donation, copies: int, level_before: Level
) -> None:
    notify_donor(db, now, donor, "donation_received", _received_text(donation, copies), donation)
    level_after = level_of(usage.donor_year_value(db, donor.id, now.year))
    if reached_higher_level(level_before, level_after):
        notify_donor(db, now, donor, "donor_level_reached", _level_text(level_after, now.year), donation)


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
    donor = required(db.get(Donor, donation.donor_id), f"donor {donation.donor_id} of donation {donation.id}")
    level_before = level_of(usage.donor_year_value(db, donor.id, now.year))
    received = _create_copies(db, now, actor, holidays, donation, entries, items)
    _finish_receiving(db, now, actor, donation, items, received)
    _notify_received(db, now, donor, donation, received.copies_total, level_before)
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
    donor = required(db.get(Donor, donation.donor_id), f"donor {donation.donor_id} of donation {donation.id}")
    by_item: dict[int, list[Receiving]] = defaultdict(list)
    for r in receivings:
        by_item[r.item_id].append(r)
    lines: list[ReceiptLineOut] = []
    for item in offers.items_of(db, donation.id):
        mine = by_item.get(item.id)
        if not mine:
            continue
        unit_value = required(item.estimated_value, f"estimated_value of item {item.id}")
        lines.append(
            ReceiptLineOut(
                item_id=item.id,
                title=item.title,
                copies=sum(r.copies for r in mine),
                value_per_copy=format_amount(unit_value),
                value=format_amount(sum((r.value for r in mine), ZERO)),
            )
        )
    first, last = date_range(r.received_on for r in receivings)
    return ReceiptOut(
        receipt_no=donation.receipt_no,
        donor=ReceiptDonorOut(id=donor.id, name=donor.name, kind=donor.kind),
        branch_id=donation.branch_id,
        first_received_on=fmt_date(first),
        last_received_on=fmt_date(last),
        lines=lines,
        total_copies=sum(r.copies for r in receivings),
        total_value=format_amount(sum((r.value for r in receivings), ZERO)),
    )


def process(db: Session, now: datetime.datetime, actor: User) -> int:
    """LIB-DON-27."""
    late = db.scalars(
        sa.select(Donation)
        .where(Donation.status.in_(usage.PENDING_RECEIVE_STATUSES), Donation.expected_by < now.date())
        .order_by(Donation.id)
    ).all()
    donors: dict[int, Donor] = {}
    if late:
        donor_ids = {d.donor_id for d in late}
        donors = {d.id: d for d in db.scalars(sa.select(Donor).where(Donor.id.in_(donor_ids)))}
    for donation in late:
        donation.status = STATUS_EXPIRED
        notify_donor(db, now, donors.get(donation.donor_id), "donation_expired", _expired_text(donation), donation)
    record(
        db,
        at=now,
        event="donations_processed",
        actor_user_id=actor.id,
        entity_type="donation",
        entity_id=None,
        details={"expired": len(late), "donation_ids": [d.id for d in late]},
    )
    return len(late)
