"""Business logic of module 12: purchasing (LIB-PUR-01 to LIB-PUR-09)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any, TypeVar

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
    CANCELLED,
    DRAFT,
    ORDERED,
    PARTIALLY_RECEIVED,
    RECEIVABLE_STATUSES,
    RECEIVED,
    PurchaseOrder,
    PurchaseOrderLine,
    Supplier,
)
from lms.purchasing.schemas import LineIn, ReceiveLineIn

_Entity = TypeVar("_Entity")

# --- shared helpers ---------------------------------------------------------------


def _not_found(resource: str, label: str, entity_id: int) -> NotFound:
    """The 404 for an addressed resource (as opposed to a reference in a request body)."""
    return NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})


def _load_reference(db: Session, model: type[_Entity], field: str, entity_id: int) -> _Entity:
    """Load an entity referenced by a request field; 404 with the field name if it is missing."""
    entity = db.get(model, entity_id)
    if entity is None:
        raise reference_not_found(field, entity_id)
    return entity


def _record_supplier_event(
    db: Session, now: datetime.datetime, actor: User, supplier: Supplier, event: str, details: dict[str, Any]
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


def _record_order_event(
    db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder, event: str, details: dict[str, Any]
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
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise _not_found("supplier", "Supplier", supplier_id)
    return supplier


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
    _record_supplier_event(
        db, now, actor, supplier, "supplier_created", {"name": name, "email": email, "phone": phone}
    )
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
        if name == "name":
            supplier.name_key = normalize(value)
    if diff:
        _record_supplier_event(db, now, actor, supplier, "supplier_updated", diff)
    return supplier


def supplier_list_stmt(q: str | None, is_active: bool | None) -> sa.Select[tuple[Supplier]]:
    stmt = sa.select(Supplier).order_by(Supplier.name_key, Supplier.id)
    needle = normalize(q.strip()) if q is not None else ""
    if needle:
        stmt = stmt.where(Supplier.name_key.contains(needle, autoescape=True))
    if is_active is not None:
        stmt = stmt.where(Supplier.is_active == is_active)
    return stmt


# --- orders: helpers --------------------------------------------------------------


def get_order_or_404(db: Session, order_id: int) -> PurchaseOrder:
    order = db.get(PurchaseOrder, order_id)
    if order is None:
        raise _not_found("purchase_order", "Purchase order", order_id)
    return order


def order_lines(db: Session, order_id: int) -> list[PurchaseOrderLine]:
    return list(
        db.scalars(
            sa.select(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order_id).order_by(PurchaseOrderLine.id)
        )
    )


def _invalid_status(order: PurchaseOrder, action: str) -> Conflict:
    return Conflict(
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


def _load_references(
    db: Session, supplier_id: int | None, branch_id: int | None, lines: list[LineIn] | None
) -> tuple[Supplier | None, Branch | None]:
    """Load the supplier and branch (404 per request field) and check the books of the lines.

    A reference that is ``None`` is not part of the request and is not loaded.
    """
    supplier = None if supplier_id is None else _load_reference(db, Supplier, "supplier_id", supplier_id)
    branch = None if branch_id is None else _load_reference(db, Branch, "branch_id", branch_id)
    if lines is not None:
        _require_books(db, lines)
    return supplier, branch


def _require_active_branch(branch: Branch, field: str = "branch_id") -> None:
    """The single place of the module that raises ``BRANCH_INACTIVE``.

    LIB-BR-04: callers run it before all other 409 checks.
    """
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
        )


def _require_active_supplier(supplier: Supplier) -> None:
    if not supplier.is_active:
        raise Conflict("The supplier is inactive", code="SUPPLIER_INACTIVE", details={"id": supplier.id})


def _check_references_active(branch: Branch | None, supplier: Supplier | None) -> None:
    """Branch first (LIB-BR-04), then supplier; a reference that is ``None`` is skipped."""
    if branch is not None:
        _require_active_branch(branch)
    if supplier is not None:
        _require_active_supplier(supplier)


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
    supplier, branch = _load_references(db, supplier_id, branch_id, lines)
    _check_references_active(branch, supplier)

    order = PurchaseOrder(
        supplier_id=supplier_id, branch_id=branch_id, status=DRAFT, created_by=actor.id, created_at=now
    )
    db.add(order)
    db.flush()
    _add_lines(db, order, lines)
    _record_order_event(
        db,
        now,
        actor,
        order,
        "purchase_order_created",
        {"supplier_id": supplier_id, "branch_id": branch_id, "lines": _lines_details(lines)},
    )
    return order


def _check_editable(order: PurchaseOrder, supplier: Supplier | None, branch: Branch | None) -> None:
    """Order of the 409 checks of LIB-PUR-03: inactive branch, order status, inactive supplier."""
    if branch is not None:
        _require_active_branch(branch)
    if order.status != DRAFT:
        raise _invalid_status(order, "editing")
    if supplier is not None:
        _require_active_supplier(supplier)


def _apply_scalar_fields(order: PurchaseOrder, fields: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Set ``supplier_id`` and ``branch_id`` if present; return the diff for the audit entry."""
    diff: dict[str, dict[str, Any]] = {}
    for name in ("supplier_id", "branch_id"):
        if name in fields:
            diff.update(changes({name: getattr(order, name)}, {name: fields[name]}))
            setattr(order, name, fields[name])
    return diff


def _replace_lines(db: Session, order: PurchaseOrder, lines: list[LineIn]) -> dict[str, Any] | None:
    """Replace all lines of the order; return the old and new lines if they differ."""
    old = _lines_details(order_lines(db, order.id))
    new = _lines_details(lines)
    db.execute(sa.delete(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order.id))
    db.flush()
    _add_lines(db, order, lines)
    return {"old": old, "new": new} if old != new else None


def update_order(
    db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder, fields: dict[str, Any]
) -> PurchaseOrder:
    """LIB-PUR-03. ``fields`` holds only the fields present in the request."""
    supplier, branch = _load_references(db, fields.get("supplier_id"), fields.get("branch_id"), fields.get("lines"))
    _check_editable(order, supplier, branch)

    diff = _apply_scalar_fields(order, fields)
    if "lines" in fields:
        lines_diff = _replace_lines(db, order, fields["lines"])
        if lines_diff is not None:
            diff["lines"] = lines_diff
    if diff:
        _record_order_event(db, now, actor, order, "purchase_order_updated", diff)
    return order


# --- orders: status changes -------------------------------------------------------


def submit_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-04."""
    if order.status != DRAFT:
        raise _invalid_status(order, "submit")
    lines = order_lines(db, order.id)
    if not lines:
        raise Conflict("The purchase order has no lines", code="ORDER_EMPTY", details={"id": order.id})
    order.status = ORDERED
    order.ordered_on = now.date()
    _record_order_event(
        db,
        now,
        actor,
        order,
        "purchase_order_submitted",
        {"ordered_on": order.ordered_on.isoformat(), "lines": len(lines)},
    )
    return order


def cancel_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-05."""
    if order.status not in CANCELLABLE_STATUSES:
        raise _invalid_status(order, "cancel")
    old = order.status
    order.status = CANCELLED
    _record_order_event(
        db, now, actor, order, "purchase_order_cancelled", {"status": {"old": old, "new": CANCELLED}}
    )
    return order


# --- orders: receiving ----------------------------------------------------------


def _resolve_request_lines(
    db: Session, order: PurchaseOrder, request_lines: list[ReceiveLineIn]
) -> dict[int, PurchaseOrderLine]:
    """Return the lines of the order by id; 404 if the request names a line of another order."""
    lines = {line.id: line for line in order_lines(db, order.id)}
    for index, received in enumerate(request_lines):
        if received.line_id not in lines:
            raise NotFound(
                f"line_id {received.line_id} is not a line of this order",
                details={"field": f"lines[{index}].line_id", "id": received.line_id},
            )
    return lines


def _check_receivable(db: Session, order: PurchaseOrder) -> None:
    """Branch active (LIB-BR-04, first), then order status."""
    branch = _load_reference(db, Branch, "branch_id", order.branch_id)
    _require_active_branch(branch)
    if order.status not in RECEIVABLE_STATUSES:
        raise _invalid_status(order, "receive")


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


def _check_barcodes_unique(request_lines: list[ReceiveLineIn]) -> None:
    seen: set[str] = set()
    for received in request_lines:
        for barcode in received.barcodes:
            if barcode in seen:
                raise Conflict("The barcode is repeated in the request", details={"field": "barcodes", "value": barcode})
            seen.add(barcode)


def _create_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    order: PurchaseOrder,
    lines: dict[int, PurchaseOrderLine],
    request_lines: list[ReceiveLineIn],
) -> list[dict[str, Any]]:
    """Add a copy per received barcode, count it on its line, and describe it for the audit entry."""
    today = now.date()
    new_copies: list[dict[str, Any]] = []
    for received in request_lines:
        line = lines[received.line_id]
        book = _load_reference(db, Book, "book_id", line.book_id)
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


def _status_after_receive(lines: dict[int, PurchaseOrderLine]) -> str:
    fully_received = all(ln.received_quantity == ln.quantity for ln in lines.values())
    return RECEIVED if fully_received else PARTIALLY_RECEIVED


def receive_order(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    order: PurchaseOrder,
    request_lines: list[ReceiveLineIn],
) -> PurchaseOrder:
    """LIB-PUR-06 to LIB-PUR-08."""
    lines = _resolve_request_lines(db, order, request_lines)
    _check_receivable(db, order)
    _check_quantities(lines, request_lines)
    _check_barcodes_unique(request_lines)

    new_copies = _create_copies(db, now, actor, holidays, order, lines, request_lines)

    old = order.status
    order.status = _status_after_receive(lines)
    _record_order_event(
        db,
        now,
        actor,
        order,
        "purchase_order_received",
        {"copies": new_copies, "status": {"old": old, "new": order.status}},
    )
    return order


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
