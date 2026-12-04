"""Purchase order business logic of module 12 (LIB-PUR-02 to LIB-PUR-09)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.catalog.release import release_copy
from lms.catalog.service import add_copy
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.core.money import format_amount
from lms.digital.models import DigitalLicense
from lms.donations.usage import pending_book_ids
from lms.purchasing.models import PurchaseOrder, PurchaseOrderLine, Supplier
from lms.purchasing.schemas import LineIn, OrderOut, ReceiveLineIn, order_out
from lms.purchasing.suppliers import check_supplier_active
from lms.suggestions import arrival as suggestion_arrival
from lms.suggestions import usage as suggestion_usage

DRAFT = "draft"
ORDERED = "ordered"
PARTIALLY_RECEIVED = "partially_received"
RECEIVED = "received"
CANCELLED = "cancelled"

_RECEIVABLE = (ORDERED, PARTIALLY_RECEIVED)
_CANCELLABLE = (DRAFT, ORDERED)


# --- lookups and helpers ------------------------------------------------------------


def get_order_or_404(db: Session, order_id: int) -> PurchaseOrder:
    order = db.get(PurchaseOrder, order_id)
    if order is None:
        raise NotFound(
            f"Purchase order {order_id} does not exist", details={"resource": "purchase_order", "id": order_id}
        )
    return order


def order_lines(db: Session, order_id: int) -> list[PurchaseOrderLine]:
    return list(
        db.scalars(
            sa.select(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order_id).order_by(PurchaseOrderLine.id)
        )
    )


def order_response(db: Session, order: PurchaseOrder) -> OrderOut:
    """The API representation of an order, with ``suggestion_ids`` (LIB-SUG-40)."""
    return order_out(order, order_lines(db, order.id), suggestion_usage.order_suggestion_ids(db, order.id))


def _record_order_event(
    db: Session, now: datetime.datetime, actor: User, event: str, order: PurchaseOrder, details: dict[str, Any]
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="purchase_order",
        entity_id=order.id,
        details=details,
    )


def _invalid_status(order: PurchaseOrder, action: str) -> Conflict:
    return Conflict(
        f"Purchase order {order.id} has status {order.status}: {action} is not allowed",
        code="INVALID_ORDER_STATUS",
        details={"id": order.id, "status": order.status},
    )


def _require_supplier(db: Session, supplier_id: int) -> Supplier:
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise reference_not_found("supplier_id", supplier_id)
    return supplier


def _require_branch(db: Session, branch_id: int) -> Branch:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    return branch


def _require_books(db: Session, lines: list[LineIn]) -> None:
    for index, line in enumerate(lines):
        if db.get(Book, line.book_id) is None:
            raise NotFound(
                f"book_id {line.book_id} does not exist",
                details={"field": f"lines[{index}].book_id", "id": line.book_id},
            )


def _check_branch_active(branch: Branch, field: str) -> None:
    """LIB-BR-04: runs before all other 409 checks."""
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
        )


def _lines_details(lines: list[LineIn] | list[PurchaseOrderLine]) -> list[dict[str, Any]]:
    return [
        {"book_id": ln.book_id, "quantity": ln.quantity, "unit_price": format_amount(ln.unit_price)} for ln in lines
    ]


def _add_lines(db: Session, order: PurchaseOrder, lines: list[LineIn]) -> None:
    db.add_all(
        PurchaseOrderLine(
            order_id=order.id, book_id=ln.book_id, quantity=ln.quantity, unit_price=ln.unit_price, received_quantity=0
        )
        for ln in lines
    )
    db.flush()


# --- create and edit ----------------------------------------------------------------


def create_order(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    supplier_id: int,
    branch_id: int,
    lines: list[LineIn],
) -> PurchaseOrder:
    """LIB-PUR-02."""
    supplier = _require_supplier(db, supplier_id)
    branch = _require_branch(db, branch_id)
    _require_books(db, lines)
    _check_branch_active(branch, "branch_id")
    check_supplier_active(supplier)

    order = PurchaseOrder(supplier_id=supplier_id, branch_id=branch_id, status=DRAFT, created_by=actor.id, created_at=now)
    db.add(order)
    db.flush()
    _add_lines(db, order, lines)
    _record_order_event(
        db,
        now,
        actor,
        "purchase_order_created",
        order,
        {"supplier_id": supplier_id, "branch_id": branch_id, "lines": _lines_details(lines)},
    )
    return order


def _replace_lines(db: Session, order: PurchaseOrder, lines: list[LineIn]) -> dict[str, Any]:
    """Replace the lines of a draft order; returns the audit diff entry (empty if nothing changed)."""
    old = _lines_details(order_lines(db, order.id))
    new = _lines_details(lines)
    db.execute(sa.delete(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order.id))
    db.flush()
    _add_lines(db, order, lines)
    suggestion_usage.on_order_lines_replaced(db, order.id, {ln.book_id for ln in lines})  # LIB-SUG-29
    return {"lines": {"old": old, "new": new}} if old != new else {}


def update_order(
    db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder, fields: dict[str, Any]
) -> PurchaseOrder:
    """LIB-PUR-03. ``fields`` holds only the fields present in the request."""
    supplier = _require_supplier(db, fields["supplier_id"]) if "supplier_id" in fields else None
    branch = _require_branch(db, fields["branch_id"]) if "branch_id" in fields else None
    if "lines" in fields:
        _require_books(db, fields["lines"])
    if branch is not None:
        _check_branch_active(branch, "branch_id")
    if order.status != DRAFT:
        raise _invalid_status(order, "editing")
    if supplier is not None:
        check_supplier_active(supplier)

    diff: dict[str, Any] = {}
    for name in ("supplier_id", "branch_id"):
        if name in fields:
            diff.update(changes({name: getattr(order, name)}, {name: fields[name]}))
            setattr(order, name, fields[name])
    if "lines" in fields:
        diff.update(_replace_lines(db, order, fields["lines"]))
    if diff:
        _record_order_event(db, now, actor, "purchase_order_updated", order, diff)
    return order


# --- status changes -----------------------------------------------------------------


def submit_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-04."""
    if order.status != DRAFT:
        raise _invalid_status(order, "submit")
    lines = order_lines(db, order.id)
    if not lines:
        raise Conflict("The purchase order has no lines", code="ORDER_EMPTY", details={"id": order.id})
    pending = pending_book_ids(db, order.branch_id, [line.book_id for line in lines])
    if pending:  # LIB-DON-35
        raise Conflict(
            "A donation for the branch is still expected for a book of the order",
            code="DONATION_PENDING",
            details={"book_ids": pending},
        )
    order.status = ORDERED
    order.ordered_on = now.date()
    _record_order_event(
        db,
        now,
        actor,
        "purchase_order_submitted",
        order,
        {"ordered_on": order.ordered_on.isoformat(), "lines": len(lines)},
    )
    return order


def cancel_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-05."""
    if order.status not in _CANCELLABLE:
        raise _invalid_status(order, "cancel")
    if db.scalar(sa.select(DigitalLicense.id).where(DigitalLicense.order_id == order.id).limit(1)) is not None:
        raise Conflict(  # LIB-DIG-06
            f"Purchase order {order.id} is referenced by a digital license",
            code="ORDER_HAS_LICENSE",
            details={"id": order.id},
        )
    old = order.status
    order.status = CANCELLED
    suggestion_usage.on_order_cancelled(db, order.id)  # LIB-SUG-29
    _record_order_event(
        db, now, actor, "purchase_order_cancelled", order, {"status": {"old": old, "new": CANCELLED}}
    )
    return order


# --- receiving ----------------------------------------------------------------------


def _check_receive_request(lines: dict[int, PurchaseOrderLine], request_lines: list[ReceiveLineIn]) -> None:
    """The 409 checks of a receipt; they run in the order of LIB-PUR-06 to LIB-PUR-08."""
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
    """Create the copies of one received line; returns their audit entries."""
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
    return [{"line_id": line.id, "copy_id": copy.id, "barcode": copy.barcode} for copy in copies]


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
    for index, received in enumerate(request_lines):
        if received.line_id not in lines:
            raise NotFound(
                f"line_id {received.line_id} is not a line of this order",
                details={"field": f"lines[{index}].line_id", "id": received.line_id},
            )
    branch = db.get(Branch, order.branch_id)
    assert branch is not None
    _check_branch_active(branch, "branch_id")
    if order.status not in _RECEIVABLE:
        raise _invalid_status(order, "receive")
    _check_receive_request(lines, request_lines)

    new_copies: list[dict[str, Any]] = []
    for received in request_lines:
        new_copies += _receive_line(db, now, actor, holidays, order, lines[received.line_id], received.barcodes)

    old = order.status
    fully_received = all(ln.received_quantity == ln.quantity for ln in lines.values())
    order.status = RECEIVED if fully_received else PARTIALLY_RECEIVED
    _record_order_event(
        db,
        now,
        actor,
        "purchase_order_received",
        order,
        {"copies": new_copies, "status": {"old": old, "new": order.status}},
    )
    return order


# --- listing ------------------------------------------------------------------------


def order_list_stmt(
    *, status: str | None, supplier_id: int | None, branch_id: int | None
) -> sa.Select[tuple[PurchaseOrder]]:
    """LIB-PUR-09."""
    stmt = sa.select(PurchaseOrder).order_by(PurchaseOrder.id.desc())
    if status is not None:
        stmt = stmt.where(PurchaseOrder.status == status)
    if supplier_id is not None:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    if branch_id is not None:
        stmt = stmt.where(PurchaseOrder.branch_id == branch_id)
    return stmt
