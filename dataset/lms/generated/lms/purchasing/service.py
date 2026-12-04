"""Business logic of module 12: purchasing (LIB-PUR-01 to LIB-PUR-09).

Check order for order operations (LIB-COM-28): references that do not exist (404)
come first; then the inactive-branch check (LIB-BR-04), which runs before all other
409 checks; then the remaining state checks (order status, inactive supplier, ...).
The ``_check_*`` helpers below raise the matching error and are called in that order.
"""

from __future__ import annotations

import datetime
from collections.abc import Collection, Container, Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.catalog.service import add_copy
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.purchasing.models import (
    CANCELLABLE_STATUSES,
    RECEIVABLE_STATUSES,
    STATUS_CANCELLED,
    STATUS_DRAFT,
    STATUS_ORDERED,
    STATUS_PARTIALLY_RECEIVED,
    STATUS_RECEIVED,
    PurchaseOrder,
    PurchaseOrderLine,
    Supplier,
)
from lms.purchasing.schemas import LineIn, ReceiveLineIn

# Header fields of an order that a patch may change.
_ORDER_HEADER_FIELDS = ("supplier_id", "branch_id")

# --- shared helpers ---------------------------------------------------------------


def _get_or_404[T](db: Session, model: type[T], entity_id: int, label: str, resource: str) -> T:
    entity = db.get(model, entity_id)
    if entity is None:
        raise NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})
    return entity


def _record_supplier(
    db: Session, now: datetime.datetime, actor: User, event: str, supplier: Supplier, details: dict[str, Any]
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="supplier",
        entity_id=supplier.id,
        details=details,
    )


def _record_order(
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


# --- suppliers ------------------------------------------------------------------


def get_supplier_or_404(db: Session, supplier_id: int) -> Supplier:
    return _get_or_404(db, Supplier, supplier_id, "Supplier", "supplier")


def _check_unique_name(db: Session, name: str, *, own_id: int | None = None) -> None:
    stmt = sa.select(Supplier.id).where(Supplier.name_key == normalize(name))
    if own_id is not None:
        stmt = stmt.where(Supplier.id != own_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A supplier with this name already exists", details={"field": "name"})


def create_supplier(
    db: Session, now: datetime.datetime, actor: User, *, name: str, email: str | None, phone: str | None
) -> Supplier:
    """LIB-PUR-01."""
    _check_unique_name(db, name)
    supplier = Supplier(name=name, name_key=normalize(name), email=email, phone=phone, is_active=True)
    db.add(supplier)
    db.flush()
    _record_supplier(db, now, actor, "supplier_created", supplier, {"name": name, "email": email, "phone": phone})
    return supplier


def update_supplier(
    db: Session, now: datetime.datetime, actor: User, supplier: Supplier, fields: dict[str, Any]
) -> Supplier:
    """LIB-PUR-01. ``fields`` holds only the fields present in the request."""
    if "name" in fields:
        _check_unique_name(db, fields["name"], own_id=supplier.id)
    diff = changes({name: getattr(supplier, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(supplier, name, value)
    if "name" in fields:
        supplier.name_key = normalize(supplier.name)
    if diff:
        _record_supplier(db, now, actor, "supplier_updated", supplier, diff)
    return supplier


def _normalized_query(q: str | None) -> str:
    """The search text of a ``q`` filter: trimmed and normalized (LIB-COM-30); empty if absent."""
    return normalize(q.strip()) if q is not None else ""


def supplier_list_stmt(q: str | None, is_active: bool | None) -> sa.Select[tuple[Supplier]]:
    stmt = sa.select(Supplier).order_by(Supplier.name_key, Supplier.id)
    needle = _normalized_query(q)
    if needle:
        stmt = stmt.where(Supplier.name_key.contains(needle, autoescape=True))
    for column, value in ((Supplier.is_active, is_active),):
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


# --- orders: helpers --------------------------------------------------------------


def get_order_or_404(db: Session, order_id: int) -> PurchaseOrder:
    return _get_or_404(db, PurchaseOrder, order_id, "Purchase order", "purchase_order")


def order_lines(db: Session, order_id: int) -> list[PurchaseOrderLine]:
    return list(
        db.scalars(
            sa.select(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order_id).order_by(PurchaseOrderLine.id)
        )
    )


def _load_supplier(db: Session, supplier_id: int) -> Supplier:
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise reference_not_found("supplier_id", supplier_id)
    return supplier


def _load_branch(db: Session, branch_id: int) -> Branch:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    return branch


def _load_book(db: Session, book_id: int) -> Book:
    book = db.get(Book, book_id)
    if book is None:
        raise reference_not_found("book_id", book_id)
    return book


def _check_order_status(order: PurchaseOrder, allowed: Collection[str], action: str) -> None:
    if order.status not in allowed:
        raise Conflict(
            f"Purchase order {order.id} has status {order.status}: {action} is not allowed",
            code="INVALID_ORDER_STATUS",
            details={"id": order.id, "status": order.status},
        )


def _require_books(db: Session, lines: list[LineIn]) -> None:
    for index, line in enumerate(lines):
        if db.get(Book, line.book_id) is None:
            raise NotFound(
                f"book_id {line.book_id} does not exist",
                details={"field": f"lines[{index}].book_id", "id": line.book_id},
            )


def _check_branch_active(branch: Branch, field: str) -> None:
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
        )


def _check_supplier_active(supplier: Supplier) -> None:
    if not supplier.is_active:
        raise Conflict("The supplier is inactive", code="SUPPLIER_INACTIVE", details={"id": supplier.id})


def _lines_details(lines: list[LineIn] | list[PurchaseOrderLine]) -> list[dict[str, Any]]:
    return [
        {"book_id": ln.book_id, "quantity": ln.quantity, "unit_price": format_amount(ln.unit_price)} for ln in lines
    ]


def _add_lines(db: Session, order: PurchaseOrder, lines: list[LineIn]) -> None:
    db.add_all(
        PurchaseOrderLine(order_id=order.id, book_id=ln.book_id, quantity=ln.quantity, unit_price=ln.unit_price)
        for ln in lines
    )
    db.flush()


# --- orders: create and edit ----------------------------------------------------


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
    supplier = _load_supplier(db, supplier_id)
    branch = _load_branch(db, branch_id)
    _require_books(db, lines)
    _check_branch_active(branch, "branch_id")
    _check_supplier_active(supplier)

    order = PurchaseOrder(
        supplier_id=supplier_id, branch_id=branch_id, status=STATUS_DRAFT, created_by=actor.id, created_at=now
    )
    db.add(order)
    db.flush()
    _add_lines(db, order, lines)
    _record_order(
        db,
        now,
        actor,
        "purchase_order_created",
        order,
        {"supplier_id": supplier_id, "branch_id": branch_id, "lines": _lines_details(lines)},
    )
    return order


def _check_update_references(db: Session, fields: dict[str, Any]) -> tuple[Supplier | None, Branch | None]:
    """404 checks of an order patch; returns the new supplier and branch if the patch has them."""
    supplier = _load_supplier(db, fields["supplier_id"]) if "supplier_id" in fields else None
    branch = _load_branch(db, fields["branch_id"]) if "branch_id" in fields else None
    if "lines" in fields:
        _require_books(db, fields["lines"])
    return supplier, branch


def _check_update_state(order: PurchaseOrder, supplier: Supplier | None, branch: Branch | None) -> None:
    """409 checks of an order patch."""
    if branch is not None:
        _check_branch_active(branch, "branch_id")
    _check_order_status(order, (STATUS_DRAFT,), "editing")
    if supplier is not None:
        _check_supplier_active(supplier)


def _apply_header_changes(order: PurchaseOrder, fields: dict[str, Any]) -> dict[str, dict[str, Any]]:
    new = {name: fields[name] for name in _ORDER_HEADER_FIELDS if name in fields}
    diff = changes({name: getattr(order, name) for name in new}, new)
    for name, value in new.items():
        setattr(order, name, value)
    return diff


def _replace_lines(db: Session, order: PurchaseOrder, lines: list[LineIn]) -> dict[str, Any] | None:
    """Replace all lines of the order; returns the audit diff of the lines, or None if unchanged."""
    old_details = _lines_details(order_lines(db, order.id))
    new_details = _lines_details(lines)
    db.execute(sa.delete(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order.id))
    db.flush()
    _add_lines(db, order, lines)
    return {"old": old_details, "new": new_details} if old_details != new_details else None


def update_order(
    db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder, fields: dict[str, Any]
) -> PurchaseOrder:
    """LIB-PUR-03. ``fields`` holds only the fields present in the request."""
    supplier, branch = _check_update_references(db, fields)
    _check_update_state(order, supplier, branch)

    diff = _apply_header_changes(order, fields)
    if "lines" in fields:
        lines_diff = _replace_lines(db, order, fields["lines"])
        if lines_diff is not None:
            diff["lines"] = lines_diff
    if diff:
        _record_order(db, now, actor, "purchase_order_updated", order, diff)
    return order


# --- orders: status changes -------------------------------------------------------


def submit_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-04."""
    _check_order_status(order, (STATUS_DRAFT,), "submit")
    lines = order_lines(db, order.id)
    if not lines:
        raise Conflict("The purchase order has no lines", code="ORDER_EMPTY", details={"id": order.id})
    order.status = STATUS_ORDERED
    order.ordered_on = now.date()
    _record_order(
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
    _check_order_status(order, CANCELLABLE_STATUSES, "cancel")
    old = order.status
    order.status = STATUS_CANCELLED
    _record_order(
        db, now, actor, "purchase_order_cancelled", order, {"status": {"old": old, "new": STATUS_CANCELLED}}
    )
    return order


# --- orders: receiving --------------------------------------------------------------


def _check_request_lines_exist(lines: dict[int, PurchaseOrderLine], request_lines: list[ReceiveLineIn]) -> None:
    for index, received in enumerate(request_lines):
        if received.line_id not in lines:
            raise NotFound(
                f"line_id {received.line_id} is not a line of this order",
                details={"field": f"lines[{index}].line_id", "id": received.line_id},
            )


def _check_receive_quantities(lines: dict[int, PurchaseOrderLine], request_lines: list[ReceiveLineIn]) -> None:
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


def _check_barcodes_unique(request_lines: list[ReceiveLineIn]) -> None:
    seen: set[str] = set()
    for received in request_lines:
        for barcode in received.barcodes:
            if barcode in seen:
                raise Conflict("The barcode is repeated in the request", details={"field": "barcodes", "value": barcode})
            seen.add(barcode)


def _create_received_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    order: PurchaseOrder,
    lines: dict[int, PurchaseOrderLine],
    request_lines: list[ReceiveLineIn],
) -> list[dict[str, Any]]:
    """Create a copy for every received barcode and update the received quantities of the lines."""
    today = now.date()
    new_copies: list[dict[str, Any]] = []
    for received in request_lines:
        line = lines[received.line_id]
        book = _load_book(db, line.book_id)
        for barcode in received.barcodes:
            copy = add_copy(
                db,
                now,
                actor,
                book,
                barcode=barcode,
                home_branch_id=order.branch_id,
                price=line.unit_price,
                acquired_on=today,
                shelf_location=None,
                holidays=holidays,
            )
            new_copies.append({"line_id": line.id, "copy_id": copy.id, "barcode": barcode})
        line.received_quantity += len(received.barcodes)
    return new_copies


def _final_status(lines: Iterable[PurchaseOrderLine]) -> str:
    """The status of an order after receiving: received if every line is complete."""
    if all(ln.received_quantity == ln.quantity for ln in lines):
        return STATUS_RECEIVED
    return STATUS_PARTIALLY_RECEIVED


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
    _check_request_lines_exist(lines, request_lines)
    _check_branch_active(_load_branch(db, order.branch_id), "branch_id")
    _check_order_status(order, RECEIVABLE_STATUSES, "receive")
    _check_receive_quantities(lines, request_lines)
    _check_barcodes_unique(request_lines)

    new_copies = _create_received_copies(db, now, actor, holidays, order, lines, request_lines)

    old = order.status
    order.status = _final_status(lines.values())
    _record_order(
        db,
        now,
        actor,
        "purchase_order_received",
        order,
        {"copies": new_copies, "status": {"old": old, "new": order.status}},
    )
    return order


# --- orders: listing ----------------------------------------------------------------


def order_list_stmt(
    *, status: str | None, supplier_id: int | None, branch_id: int | None
) -> sa.Select[tuple[PurchaseOrder]]:
    """LIB-PUR-09."""
    stmt = sa.select(PurchaseOrder).order_by(PurchaseOrder.id.desc())
    filters = (
        (PurchaseOrder.status, status),
        (PurchaseOrder.supplier_id, supplier_id),
        (PurchaseOrder.branch_id, branch_id),
    )
    for column, value in filters:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt
