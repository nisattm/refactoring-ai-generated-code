"""Business logic of module 12: purchasing (LIB-PUR-01 to LIB-PUR-09)."""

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
from lms.catalog.service import add_copy
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.purchasing.models import OrderStatus, PurchaseOrder, PurchaseOrderLine, Supplier
from lms.purchasing.schemas import LineIn, ReceiveLineIn

SUPPLIER_ENTITY = "supplier"
ORDER_ENTITY = "purchase_order"


def _audit(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    entity_type: str,
    entity_id: int,
    details: dict[str, Any],
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


# --- suppliers ------------------------------------------------------------------


def get_supplier_or_404(db: Session, supplier_id: int) -> Supplier:
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise NotFound(f"Supplier {supplier_id} does not exist", details={"resource": "supplier", "id": supplier_id})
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
    _audit(
        db,
        now,
        actor,
        "supplier_created",
        SUPPLIER_ENTITY,
        supplier.id,
        {"name": name, "email": email, "phone": phone},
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
    if "name" in fields:
        supplier.name_key = normalize(supplier.name)
    if diff:
        _audit(db, now, actor, "supplier_updated", SUPPLIER_ENTITY, supplier.id, diff)
    return supplier


def supplier_list_stmt(q: str | None, is_active: bool | None) -> sa.Select[tuple[Supplier]]:
    stmt = sa.select(Supplier).order_by(Supplier.name_key, Supplier.id)
    needle = normalize(q.strip()) if q is not None else ""
    if needle:
        stmt = stmt.where(Supplier.name_key.contains(needle, autoescape=True))
    if is_active is not None:
        stmt = stmt.where(Supplier.is_active == is_active)
    return stmt


# --- orders: lookups and checks ---------------------------------------------------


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


def _invalid_status(order: PurchaseOrder, action: str) -> Conflict:
    return Conflict(
        f"Purchase order {order.id} has status {order.status}: {action} is not allowed",
        code="INVALID_ORDER_STATUS",
        details={"id": order.id, "status": order.status},
    )


def _check_branch_active(branch: Branch, field: str) -> None:
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
        )


def _check_supplier_active(supplier: Supplier) -> None:
    if not supplier.is_active:
        raise Conflict("The supplier is inactive", code="SUPPLIER_INACTIVE", details={"id": supplier.id})


# --- orders: lines ----------------------------------------------------------------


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


def _replace_lines(db: Session, order: PurchaseOrder, lines: list[LineIn]) -> dict[str, Any] | None:
    """Replace all lines of ``order``; return the audit diff, or ``None`` if nothing changed."""
    old = _lines_details(order_lines(db, order.id))
    new = _lines_details(lines)
    db.execute(sa.delete(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order.id))
    db.flush()
    _add_lines(db, order, lines)
    return {"old": old, "new": new} if old != new else None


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
    supplier = _require_supplier(db, supplier_id)
    branch = _require_branch(db, branch_id)
    _require_books(db, lines)
    _check_branch_active(branch, "branch_id")  # LIB-BR-04: before all other 409 checks
    _check_supplier_active(supplier)

    order = PurchaseOrder(
        supplier_id=supplier_id, branch_id=branch_id, status=OrderStatus.DRAFT, created_by=actor.id, created_at=now
    )
    db.add(order)
    db.flush()
    _add_lines(db, order, lines)
    _audit(
        db,
        now,
        actor,
        "purchase_order_created",
        ORDER_ENTITY,
        order.id,
        {"supplier_id": supplier_id, "branch_id": branch_id, "lines": _lines_details(lines)},
    )
    return order


def update_order(
    db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder, fields: dict[str, Any]
) -> PurchaseOrder:
    """LIB-PUR-03. ``fields`` holds only the fields present in the request."""
    supplier = _require_supplier(db, fields["supplier_id"]) if "supplier_id" in fields else None
    branch = _require_branch(db, fields["branch_id"]) if "branch_id" in fields else None
    if "lines" in fields:
        _require_books(db, fields["lines"])
    if branch is not None:
        _check_branch_active(branch, "branch_id")  # LIB-BR-04: before all other 409 checks
    if order.status != OrderStatus.DRAFT:
        raise _invalid_status(order, "editing")
    if supplier is not None:
        _check_supplier_active(supplier)

    references = {name: fields[name] for name in ("supplier_id", "branch_id") if name in fields}
    diff = changes({name: getattr(order, name) for name in references}, references)
    for name, value in references.items():
        setattr(order, name, value)
    if "lines" in fields:
        lines_diff = _replace_lines(db, order, fields["lines"])
        if lines_diff is not None:
            diff["lines"] = lines_diff
    if diff:
        _audit(db, now, actor, "purchase_order_updated", ORDER_ENTITY, order.id, diff)
    return order


# --- orders: status changes -------------------------------------------------------


def submit_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-04."""
    if order.status != OrderStatus.DRAFT:
        raise _invalid_status(order, "submit")
    lines = order_lines(db, order.id)
    if not lines:
        raise Conflict("The purchase order has no lines", code="ORDER_EMPTY", details={"id": order.id})
    order.status = OrderStatus.ORDERED
    order.ordered_on = now.date()
    _audit(
        db,
        now,
        actor,
        "purchase_order_submitted",
        ORDER_ENTITY,
        order.id,
        {"ordered_on": order.ordered_on.isoformat(), "lines": len(lines)},
    )
    return order


def cancel_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-05."""
    if order.status not in OrderStatus.CANCELLABLE:
        raise _invalid_status(order, "cancel")
    old = order.status
    order.status = OrderStatus.CANCELLED
    _audit(
        db,
        now,
        actor,
        "purchase_order_cancelled",
        ORDER_ENTITY,
        order.id,
        {"status": {"old": old, "new": OrderStatus.CANCELLED}},
    )
    return order


# --- orders: receiving ------------------------------------------------------------


def _require_order_lines(lines: dict[int, PurchaseOrderLine], request_lines: list[ReceiveLineIn]) -> None:
    for index, received in enumerate(request_lines):
        if received.line_id not in lines:
            raise NotFound(
                f"line_id {received.line_id} is not a line of this order",
                details={"field": f"lines[{index}].line_id", "id": received.line_id},
            )


def _check_not_over_received(lines: dict[int, PurchaseOrderLine], request_lines: list[ReceiveLineIn]) -> None:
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


def _check_distinct_barcodes(request_lines: list[ReceiveLineIn]) -> None:
    seen: set[str] = set()
    for received in request_lines:
        for barcode in received.barcodes:
            if barcode in seen:
                raise Conflict("The barcode is repeated in the request", details={"field": "barcodes", "value": barcode})
            seen.add(barcode)


def _stock_received_copies(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    order: PurchaseOrder,
    lines: dict[int, PurchaseOrderLine],
    request_lines: list[ReceiveLineIn],
) -> list[dict[str, Any]]:
    """Create one copy per received barcode and update the received quantities."""
    today = now.date()
    new_copies: list[dict[str, Any]] = []
    for received in request_lines:
        line = lines[received.line_id]
        book = db.get(Book, line.book_id)
        assert book is not None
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
    branch = _require_branch(db, order.branch_id)
    _check_branch_active(branch, "branch_id")  # LIB-BR-04: before all other 409 checks
    if order.status not in OrderStatus.RECEIVABLE:
        raise _invalid_status(order, "receive")
    _check_not_over_received(lines, request_lines)
    _check_distinct_barcodes(request_lines)

    new_copies = _stock_received_copies(db, now, actor, holidays, order, lines, request_lines)

    old = order.status
    fully_received = all(ln.received_quantity == ln.quantity for ln in lines.values())
    order.status = OrderStatus.RECEIVED if fully_received else OrderStatus.PARTIALLY_RECEIVED
    _audit(
        db,
        now,
        actor,
        "purchase_order_received",
        ORDER_ENTITY,
        order.id,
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
