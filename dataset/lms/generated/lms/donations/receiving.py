"""Receiving, receipts, expiry and recognition levels (LIB-DON-19 to LIB-DON-33)."""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Container
from dataclasses import dataclass, field
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.catalog.models import Book, Copy
from lms.catalog.service import add_copy
from lms.core.errors import Conflict, NotFound
from lms.core.money import ZERO, format_amount
from lms.donations import offers, usage
from lms.donations.common import (
    donation_event,
    fmt_date,
    get_branch,
    get_donor,
    inactive_branch,
    invalid_status,
    required,
)
from lms.donations.models import Donation, DonationItem, Donor, Receiving
from lms.donations.notify import notify_donor
from lms.donations.rules import (
    DECISION_ACCEPTED,
    PENDING_RECEIVE_STATUSES,
    STATUS_EXPIRED,
    STATUS_PARTIALLY_RECEIVED,
    STATUS_RECEIVED,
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
    """The receipt number ``DN-<year>-<n>``.

    ``n`` is the number of receipt numbers of the year that exist already, plus one: the count is the sequence.
    This works because a receipt number is given once, on the first receiving of a donation, and never removed."""
    prefix = f"DN-{year}-"
    stmt = sa.select(sa.func.count()).select_from(Donation).where(Donation.receipt_no.like(f"{prefix}%"))
    count = db.scalar(stmt) or 0
    return f"{prefix}{count + 1:04d}"


# --- receiving --------------------------------------------------------------------------------


@dataclass
class _Received:
    """What one receiving created: the copies (for the audit log) and the totals."""

    copies: list[dict[str, object]] = field(default_factory=list)
    copies_total: int = 0
    value_total: Decimal = ZERO


def _require_known_items(items: dict[int, DonationItem], entries: list[ReceiveItemIn]) -> None:
    for index, entry in enumerate(entries):
        if entry.item_id not in items:
            raise NotFound(
                f"item_id {entry.item_id} is not an item of this donation",
                details={"field": f"items.{index}.item_id", "id": entry.item_id},
            )


def _require_receivable(db: Session, donation: Donation) -> None:
    branch = get_branch(db, donation.branch_id)
    if not branch.is_active:  # LIB-BR-04
        raise inactive_branch(branch, "branch_id")
    if not donation.is_pending_receive:
        raise invalid_status(donation, "receive")


def _require_quantities(items: dict[int, DonationItem], entries: list[ReceiveItemIn]) -> None:
    for entry in entries:
        item = items[entry.item_id]
        if item.decision != DECISION_ACCEPTED:
            raise Conflict(f"Item {item.id} is not accepted", code="ITEM_NOT_ACCEPTED", details={"item_id": item.id})
    for entry in entries:
        item = items[entry.item_id]
        if item.received_quantity + len(entry.barcodes) > item.accepted_count:
            raise Conflict(
                f"Item {item.id} would receive more than the accepted quantity",
                code="RECEIVE_EXCEEDS_ACCEPTED",
                details={
                    "item_id": item.id,
                    "accepted_quantity": item.accepted_count,
                    "received_quantity": item.received_quantity,
                    "requested": len(entry.barcodes),
                },
            )


def _require_new_barcodes(db: Session, entries: list[ReceiveItemIn]) -> None:
    barcodes = [b for entry in entries for b in entry.barcodes]
    if len(set(barcodes)) != len(barcodes):
        raise Conflict("A barcode is repeated in the request", details={"field": "barcodes"})
    stored = db.scalars(sa.select(Copy.barcode).where(Copy.barcode.in_(barcodes))).first()
    if stored is not None:
        raise Conflict("A copy with this barcode already exists", details={"field": "barcodes", "value": stored})


def _check_entries(
    db: Session, donation: Donation, items: dict[int, DonationItem], entries: list[ReceiveItemIn]
) -> None:
    """The checks of a receiving, in this order (the first failing check decides the error): unknown item,
    branch, status, item not accepted, quantity exceeds the accepted one, barcodes."""
    _require_known_items(items, entries)
    _require_receivable(db, donation)
    _require_quantities(items, entries)
    _require_new_barcodes(db, entries)


def _book_of(db: Session, item: DonationItem) -> Book:
    book = db.get(Book, item.book_id) if item.book_id is not None else None
    return required(book, f"the book of donation item {item.id}")


def _create_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    donation: Donation,
    entries: list[ReceiveItemIn],
    items: dict[int, DonationItem],
) -> _Received:
    """Add a copy for every barcode and one ``Receiving`` row for every entry."""
    today = now.date()
    received = _Received()
    for entry in entries:
        item = items[entry.item_id]
        book = _book_of(db, item)
        for barcode in entry.barcodes:
            copy = add_copy(
                db,
                now,
                actor,
                book,
                barcode=barcode,
                home_branch_id=donation.branch_id,
                price=item.accepted_value,
                acquired_on=today,
                shelf_location=None,
                holidays=holidays,
                donation_id=donation.id,
            )
            received.copies.append({"item_id": item.id, "copy_id": copy.id, "barcode": barcode})
        count = len(entry.barcodes)
        value = item.accepted_value * count
        item.received_quantity += count
        db.add(Receiving(donation_id=donation.id, item_id=item.id, copies=count, value=value, received_on=today))
        received.copies_total += count
        received.value_total += value
    db.flush()
    return received


def _finish_receiving(
    db: Session,
    now: datetime.datetime,
    actor: User,
    donation: Donation,
    items: dict[int, DonationItem],
    received: _Received,
) -> None:
    """Set the received time, the receipt number (on the first receiving) and the status; write the audit entry."""
    donation.received_at = now
    if donation.receipt_no is None:
        donation.receipt_no = _next_receipt_no(db, now.date().year)
    old = donation.status
    done = all(i.received_quantity == i.accepted_quantity for i in items.values() if i.decision == DECISION_ACCEPTED)
    donation.status = STATUS_RECEIVED if done else STATUS_PARTIALLY_RECEIVED
    donation_event(
        db,
        now,
        actor.id,
        "donation_received",
        donation,
        {
            "copies": received.copies,
            "value": format_amount(received.value_total),
            "status": {"old": old, "new": donation.status},
            "receipt_no": donation.receipt_no,
        },
    )


def _received_text(donation: Donation, copies: int) -> str:
    return f"Your donation {donation.id}: {copies} copy(ies) received. Thank you!"


def _level_text(level: str, year: int) -> str:
    return f"Thank you! You reached the {level} donor level for {year}."


def _expired_text(donation: Donation) -> str:
    expected_by = donation.expected_by.isoformat() if donation.expected_by is not None else "the expected date"
    return f"Your donation {donation.id} expired because it was not received by {expected_by}."


def _notify_received(
    db: Session,
    now: datetime.datetime,
    donor: Donor,
    donation: Donation,
    copies: int,
    level_before: str,
) -> None:
    """Tell the donor about the receiving, and about a new level if the receiving reached one."""
    notify_donor(db, now, donor, "donation_received", _received_text(donation, copies), donation)
    year = now.date().year
    level_after = level_of(usage.donor_year_value(db, donor.id, year))
    if reached_higher_level(level_before, level_after):
        notify_donor(db, now, donor, "donor_level_reached", _level_text(level_after, year), donation)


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
    donor = get_donor(db, donation.donor_id)
    level_before = level_of(usage.donor_year_value(db, donor.id, now.date().year))
    received = _create_copies(db, now, actor, holidays, donation, entries, items)
    _finish_receiving(db, now, actor, donation, items, received)
    _notify_received(db, now, donor, donation, received.copies_total, level_before)
    return donation


# --- receipts ---------------------------------------------------------------------------------


def _receipt_lines(items: list[DonationItem], receivings: list[Receiving]) -> list[ReceiptLineOut]:
    """One line for every item that has receivings, in the order of the items."""
    by_item: dict[int, list[Receiving]] = defaultdict(list)
    for receiving in receivings:
        by_item[receiving.item_id].append(receiving)
    return [
        ReceiptLineOut(
            item_id=item.id,
            title=item.title,
            copies=sum(r.copies for r in by_item[item.id]),
            value_per_copy=format_amount(item.accepted_value),
            value=format_amount(sum((r.value for r in by_item[item.id]), ZERO)),
        )
        for item in items
        if item.id in by_item
    ]


def receipt(db: Session, donation: Donation) -> ReceiptOut:
    """LIB-DON-29."""
    receivings = list(
        db.scalars(sa.select(Receiving).where(Receiving.donation_id == donation.id).order_by(Receiving.id))
    )
    if not receivings:
        raise Conflict(
            "The donation has no received copies", code="RECEIPT_NOT_AVAILABLE", details={"id": donation.id}
        )
    donor = get_donor(db, donation.donor_id)
    first, last = date_range(r.received_on for r in receivings)
    return ReceiptOut(
        receipt_no=donation.receipt_no,
        donor=ReceiptDonorOut(id=donor.id, name=donor.name, kind=donor.kind),
        branch_id=donation.branch_id,
        first_received_on=fmt_date(first),
        last_received_on=fmt_date(last),
        lines=_receipt_lines(offers.items_of(db, donation.id), receivings),
        total_copies=sum(r.copies for r in receivings),
        total_value=format_amount(sum((r.value for r in receivings), ZERO)),
    )


# --- expiry -----------------------------------------------------------------------------------


def process(db: Session, now: datetime.datetime, actor: User) -> int:
    """LIB-DON-27."""
    late = db.scalars(
        sa.select(Donation)
        .where(Donation.status.in_(PENDING_RECEIVE_STATUSES), Donation.expected_by < now.date())
        .order_by(Donation.id)
    ).all()
    donor_ids = {d.donor_id for d in late}
    donors = {d.id: d for d in db.scalars(sa.select(Donor).where(Donor.id.in_(donor_ids)))} if donor_ids else {}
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
