"""Receiving, receipts, expiry and recognition levels."""

from __future__ import annotations

import dataclasses
import datetime
from collections import defaultdict
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.catalog.models import Copy
from lms.catalog.service import add_copy
from lms.core.errors import Conflict, NotFound
from lms.core.money import ZERO, format_amount
from lms.donations import offers, usage
from lms.donations.common import fmt_date, inactive_branch, invalid_status
from lms.donations.models import Donation, DonationItem, Donor, Receiving
from lms.donations.rules import (
    DECISION_ACCEPTED,
    PENDING_RECEIVE_STATUSES,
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
from lms.donations.support import get_book, get_branch, get_donor, notify_donor

NOTIFY_RECEIVED = "donation_received"
NOTIFY_LEVEL_REACHED = "donor_level_reached"
NOTIFY_EXPIRED = "donation_expired"


@dataclasses.dataclass
class _Created:
    """What a receiving created: the totals and the copies (for the audit entry)."""

    copies_total: int = 0
    value_total: Decimal = ZERO
    copies: list[dict[str, object]] = dataclasses.field(default_factory=list)


def _next_receipt_no(db: Session, year: int) -> str:
    """The next receipt number of the year, like ``DN-2026-0007``.

    The sequence is the count of the receipt numbers already given for the year, plus one."""
    prefix = f"DN-{year}-"
    count = db.scalar(
        sa.select(sa.func.count()).select_from(Donation).where(Donation.receipt_no.like(f"{prefix}%"))
    )
    return f"{prefix}{(count or 0) + 1:04d}"


def _received_text(donation: Donation, copies: int) -> str:
    return f"Your donation {donation.id}: {copies} copy(ies) received. Thank you!"


def _level_text(level: Level, year: int) -> str:
    return f"Thank you! You reached the {level} donor level for {year}."


def _expired_text(donation: Donation) -> str:
    expected_by = donation.expected_by.isoformat() if donation.expected_by is not None else "the expected date"
    return f"Your donation {donation.id} expired because it was not received by {expected_by}."


def _check_entries(
    db: Session, donation: Donation, items: dict[int, DonationItem], entries: list[ReceiveItemIn]
) -> None:
    """The checks of a receiving, in the order that decides which error is returned."""
    for index, entry in enumerate(entries):
        if entry.item_id not in items:
            raise NotFound(
                f"item_id {entry.item_id} is not an item of this donation",
                details={"field": f"items.{index}.item_id", "id": entry.item_id},
            )
    branch = get_branch(db, donation.branch_id)
    if not branch.is_active:
        raise inactive_branch(branch, "branch_id")
    if not donation.is_pending_receive:
        raise invalid_status(donation, "receive")
    for entry in entries:
        item = items[entry.item_id]
        if item.decision != DECISION_ACCEPTED:
            raise Conflict(f"Item {item.id} is not accepted", code="ITEM_NOT_ACCEPTED", details={"item_id": item.id})
    for entry in entries:
        item = items[entry.item_id]
        accepted_quantity = item.accepted_quantity_required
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


def _create_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    donation: Donation,
    entries: list[ReceiveItemIn],
    items: dict[int, DonationItem],
) -> _Created:
    """Add the copies of the entries to the catalog and write one receiving row for each entry."""
    today = now.date()
    created = _Created()
    for entry in entries:
        item = items[entry.item_id]
        unit_value = item.estimated_value_required
        book = get_book(db, item.book_id)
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
            created.copies.append({"item_id": item.id, "copy_id": copy.id, "barcode": barcode})
        count = len(entry.barcodes)
        value = unit_value * count
        item.received_quantity += count
        db.add(Receiving(donation_id=donation.id, item_id=item.id, copies=count, value=value, received_on=today))
        created.copies_total += count
        created.value_total += value
    db.flush()
    return created


def _finish_receiving(
    db: Session,
    now: datetime.datetime,
    actor: User,
    donation: Donation,
    items: dict[int, DonationItem],
    created: _Created,
) -> None:
    """Set the status and the receipt number of the donation and write the audit entry."""
    donation.received_at = now
    if donation.receipt_no is None:
        donation.receipt_no = _next_receipt_no(db, now.date().year)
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
            "copies": created.copies,
            "value": format_amount(created.value_total),
            "status": {"old": old, "new": donation.status},
            "receipt_no": donation.receipt_no,
        },
    )


def _notify_received(
    db: Session,
    now: datetime.datetime,
    donor: Donor,
    donation: Donation,
    copies_total: int,
    level_before: Level,
) -> None:
    """Tell the donor's member about the receiving, and about a level that this receiving reached."""
    if donor.member_id is None:
        return
    notify_donor(db, now, donor, NOTIFY_RECEIVED, _received_text(donation, copies_total), donation)
    year = now.date().year
    level_after = level_of(usage.donor_year_value(db, donor.id, year))
    if reached_higher_level(level_before, level_after):
        notify_donor(db, now, donor, NOTIFY_LEVEL_REACHED, _level_text(level_after, year), donation)


def receive(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    donation: Donation,
    entries: list[ReceiveItemIn],
) -> Donation:
    items = {i.id: i for i in offers.items_of(db, donation.id)}
    _check_entries(db, donation, items, entries)
    donor = get_donor(db, donation.donor_id)
    level_before = level_of(usage.donor_year_value(db, donor.id, now.date().year))
    created = _create_copies(db, now, actor, holidays, donation, entries, items)
    _finish_receiving(db, now, actor, donation, items, created)
    _notify_received(db, now, donor, donation, created.copies_total, level_before)
    return donation


def receipt(db: Session, donation: Donation) -> ReceiptOut:
    receivings = list(
        db.scalars(sa.select(Receiving).where(Receiving.donation_id == donation.id).order_by(Receiving.id))
    )
    if not receivings:
        raise Conflict(
            "The donation has no received copies", code="RECEIPT_NOT_AVAILABLE", details={"id": donation.id}
        )
    donor = get_donor(db, donation.donor_id)
    by_item: dict[int, list[Receiving]] = defaultdict(list)
    for receiving in receivings:
        by_item[receiving.item_id].append(receiving)
    lines = [
        ReceiptLineOut(
            item_id=item.id,
            title=item.title,
            copies=sum(r.copies for r in by_item[item.id]),
            value_per_copy=format_amount(item.estimated_value_required),
            value=format_amount(sum((r.value for r in by_item[item.id]), ZERO)),
        )
        for item in offers.items_of(db, donation.id)
        if item.id in by_item
    ]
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
    """Expire the donations that were not received by their expected date."""
    late = db.scalars(
        sa.select(Donation)
        .where(Donation.status.in_(PENDING_RECEIVE_STATUSES), Donation.expected_by < now.date())
        .order_by(Donation.id)
    ).all()
    donor_ids = sorted({d.donor_id for d in late})
    donors = {d.id: d for d in db.scalars(sa.select(Donor).where(Donor.id.in_(donor_ids)))}
    for donation in late:
        donation.status = STATUS_EXPIRED
        notify_donor(db, now, donors.get(donation.donor_id), NOTIFY_EXPIRED, _expired_text(donation), donation)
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
