"""Business logic of module 12: purchasing (LIB-PUR-01 to LIB-PUR-09)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any, NamedTuple, TypeVar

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
    ORDER_CANCELLED,
    ORDER_DRAFT,
    ORDER_ORDERED,
    ORDER_PARTIALLY_RECEIVED,
    ORDER_RECEIVED,
    RECEIVABLE_STATUSES,
    PurchaseOrder,
    PurchaseOrderLine,
    Supplier,
)
from lms.purchasing.schemas import LineIn, ReceiveLineIn

_T = TypeVar("_T")

# --- shared helpers -----------------------------------------------------------------


def _not_found(label: str, resource: str, entity_id: int) -> NotFound:
    return NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})


def _get_or_404(db: Session, model: type[_T], entity_id: int, label: str, resource: str) -> _T:
    entity = db.get(model, entity_id)
    if entity is None:
        raise _not_found(label, resource, entity_id)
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
    return _get_or_404(db, PurchaseOrder, order_id, "Purchase order", "purchase_order")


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


class _References(NamedTuple):
    supplier: Supplier | None
    branch: Branch | None


def _load_references(db: Session, *, supplier_id: int | None, branch_id: int | None) -> _References:
    """Load the supplier and the branch that are given; a missing one is a 404 (supplier first)."""
    supplier = _load_supplier(db, supplier_id) if supplier_id is not None else None
    branch = _load_branch(db, branch_id) if branch_id is not None else None
    return _References(supplier, branch)


def _check_branch_active(branch: Branch) -> None:
    """The only place of this module that raises BRANCH_INACTIVE (LIB-BR-04: before all other 409 checks)."""
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": "branch_id", "id": branch.id}
        )


def _check_supplier_active(supplier: Supplier) -> None:
    if not supplier.is_active:
        raise Conflict("The supplier is inactive", code="SUPPLIER_INACTIVE", details={"id": supplier.id})


def _check_references_active(*, supplier: Supplier | None = None, branch: Branch | None = None) -> None:
    """Check the given branch, then the given supplier, to be active."""
    if branch is not None:
        _check_branch_active(branch)
    if supplier is not None:
        _check_supplier_active(supplier)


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
    references = _load_references(db, supplier_id=supplier_id, branch_id=branch_id)
    _require_books(db, lines)
    _check_references_active(supplier=references.supplier, branch=references.branch)

    order = PurchaseOrder(
        supplier_id=supplier_id, branch_id=branch_id, status=ORDER_DRAFT, created_by=actor.id, created_at=now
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


def _check_editable(order: PurchaseOrder) -> None:
    if order.status != ORDER_DRAFT:
        raise _invalid_status(order, "editing")


def _apply_scalar_fields(order: PurchaseOrder, fields: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Set the supplier and the branch of the order; return the diff of what changed."""
    diff: dict[str, dict[str, Any]] = {}
    for name in ("supplier_id", "branch_id"):
        if name in fields:
            diff.update(changes({name: getattr(order, name)}, {name: fields[name]}))
            setattr(order, name, fields[name])
    return diff


def _replace_lines(
    db: Session, order: PurchaseOrder, new_lines: list[LineIn], diff: dict[str, dict[str, Any]]
) -> None:
    """Replace all lines of the order; add the change, if any, to ``diff``."""
    old = _lines_details(order_lines(db, order.id))
    new = _lines_details(new_lines)
    if old != new:
        diff["lines"] = {"old": old, "new": new}
    db.execute(sa.delete(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order.id))
    db.flush()
    _add_lines(db, order, new_lines)


def update_order(
    db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder, fields: dict[str, Any]
) -> PurchaseOrder:
    """LIB-PUR-03. ``fields`` holds only the fields present in the request."""
    references = _load_references(db, supplier_id=fields.get("supplier_id"), branch_id=fields.get("branch_id"))
    if "lines" in fields:
        _require_books(db, fields["lines"])
    # The order of the 409 checks matters: branch (LIB-BR-04), status, supplier.
    _check_references_active(branch=references.branch)
    _check_editable(order)
    _check_references_active(supplier=references.supplier)

    diff = _apply_scalar_fields(order, fields)
    if "lines" in fields:
        _replace_lines(db, order, fields["lines"], diff)
    if diff:
        _record_order_event(db, now, actor, order, "purchase_order_updated", diff)
    return order


# --- orders: status changes -------------------------------------------------------


def submit_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-04."""
    if order.status != ORDER_DRAFT:
        raise _invalid_status(order, "submit")
    lines = order_lines(db, order.id)
    if not lines:
        raise Conflict("The purchase order has no lines", code="ORDER_EMPTY", details={"id": order.id})
    order.status = ORDER_ORDERED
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
    order.status = ORDER_CANCELLED
    _record_order_event(
        db, now, actor, order, "purchase_order_cancelled", {"status": {"old": old, "new": ORDER_CANCELLED}}
    )
    return order


def _resolve_request_lines(
    db: Session, order: PurchaseOrder, request_lines: list[ReceiveLineIn]
) -> dict[int, PurchaseOrderLine]:
    """Return the lines of the order by id; every line of the request must be one of them."""
    lines = {line.id: line for line in order_lines(db, order.id)}
    for index, received in enumerate(request_lines):
        if received.line_id not in lines:
            raise NotFound(
                f"line_id {received.line_id} is not a line of this order",
                details={"field": f"lines[{index}].line_id", "id": received.line_id},
            )
    return lines


def _check_receivable(db: Session, order: PurchaseOrder) -> None:
    _check_branch_active(_load_branch(db, order.branch_id))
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
    """Create a copy per received barcode and count it on its line."""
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


def _status_after_receive(lines: dict[int, PurchaseOrderLine]) -> str:
    if all(line.received_quantity == line.quantity for line in lines.values()):
        return ORDER_RECEIVED
    return ORDER_PARTIALLY_RECEIVED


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
