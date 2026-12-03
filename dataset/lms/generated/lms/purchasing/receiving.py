"""Receiving the goods of a purchase order (LIB-PUR-06 to LIB-PUR-08)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.catalog.release import release_copy
from lms.catalog.service import add_copy
from lms.core.errors import Conflict, NotFound
from lms.purchasing.models import PurchaseOrder, PurchaseOrderLine
from lms.purchasing.orders import check_branch_active, invalid_status, order_lines
from lms.purchasing.schemas import ReceiveLineIn
from lms.suggestions import arrival as suggestion_arrival
from lms.suggestions import usage as suggestion_usage


def _require_order_lines(
    lines: dict[int, PurchaseOrderLine], request_lines: list[ReceiveLineIn]
) -> None:
    for index, received in enumerate(request_lines):
        if received.line_id not in lines:
            raise NotFound(
                f"line_id {received.line_id} is not a line of this order",
                details={"field": f"lines[{index}].line_id", "id": received.line_id},
            )


def _check_quantities(lines: dict[int, PurchaseOrderLine], request_lines: list[ReceiveLineIn]) -> None:
    for received in request_lines:
        line = lines[received.line_id]
        if line.received_quantity + len(received.barcodes) > line.quantity:
            raise Conflict(
                f"Line {line.id} would receive more than the ordered quantity",
                code="RECEIVE_EXCEEDS_ORDERED",
                details={
                    "line_id": line.id,
                    "quantity": line.quantity,
                    "received_quantity": line.received_quantity,
                    "requested": len(received.barcodes),
                },
            )


def _check_barcodes_distinct(request_lines: list[ReceiveLineIn]) -> None:
    seen: set[str] = set()
    for received in request_lines:
        for barcode in received.barcodes:
            if barcode in seen:
                raise Conflict("The barcode is repeated in the request", details={"field": "barcodes", "value": barcode})
            seen.add(barcode)


def _receive_line(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    order: PurchaseOrder,
    line: PurchaseOrderLine,
    barcodes: list[str],
) -> list[dict[str, Any]]:
    """Create the copies of one line; returns the audit entries of the new copies."""
    book = db.get(Book, line.book_id)
    assert book is not None
    # LIB-SUG-30: the suggestions of the order become available before the new copies are released.
    arriving = suggestion_usage.has_ordered(db, order.id, line.book_id)
    copies = [
        add_copy(
            db,
            now,
            actor,
            book,
            barcode=barcode,
            home_branch_id=order.branch_id,
            price=line.unit_price,
            acquired_on=now.date(),
            shelf_location=None,
            holidays=holidays,
            release=not arriving,
        )
        for barcode in barcodes
    ]
    if arriving:
        suggestion_arrival.make_available(db, now, actor, holidays, order.id, line.book_id, [c.id for c in copies])
        for copy in copies:
            release_copy(db, copy, now, holidays, actor.id)
    line.received_quantity += len(barcodes)
    return [
        {"line_id": line.id, "copy_id": copy.id, "barcode": barcode} for copy, barcode in zip(copies, barcodes)
    ]


def receive_order(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    order: PurchaseOrder,
    request_lines: list[ReceiveLineIn],
) -> PurchaseOrder:
    """LIB-PUR-06 to LIB-PUR-08."""
    lines = {line.id: line for line in order_lines(db, order.id)}
    _require_order_lines(lines, request_lines)
    branch = db.get(Branch, order.branch_id)
    assert branch is not None
    check_branch_active(branch)
    if order.status not in ("ordered", "partially_received"):
        raise invalid_status(order, "receive")
    _check_quantities(lines, request_lines)
    _check_barcodes_distinct(request_lines)

    new_copies: list[dict[str, Any]] = []
    for received in request_lines:
        new_copies += _receive_line(db, now, actor, holidays, order, lines[received.line_id], received.barcodes)

    old = order.status
    fully_received = all(ln.received_quantity == ln.quantity for ln in lines.values())
    order.status = "received" if fully_received else "partially_received"
    record(
        db,
        at=now,
        event="purchase_order_received",
        actor_user_id=actor.id,
        entity_type="purchase_order",
        entity_id=order.id,
        details={"copies": new_copies, "status": {"old": old, "new": order.status}},
    )
    return order
