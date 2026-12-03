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
from lms.catalog.release import release_copy
from lms.catalog.service import add_copy
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.digital.models import DigitalLicense
from lms.donations.usage import pending_book_ids
from lms.preservation.usage import open_job_ids_of_supplier
from lms.purchasing.models import (
    CANCELLABLE,
    CANCELLED,
    DRAFT,
    EDITABLE,
    ORDERED,
    PARTIALLY_RECEIVED,
    RECEIVABLE,
    RECEIVED,
    PurchaseOrder,
    PurchaseOrderLine,
    Supplier,
    order_total,
)
from lms.purchasing.schemas import LineIn, OrderOut, ReceiveLineIn, order_out
from lms.suggestions import arrival as suggestion_arrival
from lms.suggestions import usage as suggestion_usage

# --- shared helpers -----------------------------------------------------------------


def _record(
    db: Session,
    now: datetime.datetime,
    actor: User,
    event: str,
    entity_type: str,
    entity_id: int,
    details: dict[str, Any],
) -> None:
    """Write the audit record of a purchasing event."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def _not_found(resource: str, label: str, entity_id: int) -> NotFound:
    return NotFound(f"{label} {entity_id} does not exist", details={"resource": resource, "id": entity_id})


def _indexed_not_found(message: str, index: int, field: str, value: int) -> NotFound:
    """A 404 for a value of an element of ``lines`` in the request."""
    return NotFound(message, details={"field": f"lines[{index}].{field}", "id": value})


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
    _record(
        db, now, actor, "supplier_created", "supplier", supplier.id, {"name": name, "email": email, "phone": phone}
    )
    return supplier


def update_supplier(
    db: Session, now: datetime.datetime, actor: User, supplier: Supplier, fields: dict[str, Any]
) -> Supplier:
    """LIB-PUR-01. ``fields`` holds only the fields present in the request."""
    if fields.get("is_active") is False:  # LIB-PRE-32
        job_ids = open_job_ids_of_supplier(db, supplier.id)
        if job_ids:
            raise Conflict(
                "The supplier has open repair jobs", code="SUPPLIER_HAS_JOBS", details={"job_ids": job_ids}
            )
    if "name" in fields:
        _check_unique_name(db, fields["name"], own_id=supplier.id)
    diff = changes({name: getattr(supplier, name) for name in fields}, fields)
    for name, value in fields.items():
        setattr(supplier, name, value)
    if "name" in fields:
        supplier.name_key = normalize(supplier.name)
    if diff:
        _record(db, now, actor, "supplier_updated", "supplier", supplier.id, diff)
    return supplier


def supplier_list_stmt(q: str | None, is_active: bool | None) -> sa.Select[tuple[Supplier]]:
    stmt = sa.select(Supplier).order_by(Supplier.name_key, Supplier.id)
    needle = normalize(q.strip()) if q is not None else ""
    conditions = (
        (bool(needle), Supplier.name_key.contains(needle, autoescape=True)),
        (is_active is not None, Supplier.is_active == is_active),
    )
    for applies, condition in conditions:
        if applies:
            stmt = stmt.where(condition)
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


def order_response(db: Session, order: PurchaseOrder) -> OrderOut:
    """The API representation of an order, with ``suggestion_ids`` (LIB-SUG-40)."""
    lines = order_lines(db, order.id)
    return order_out(order, lines, suggestion_usage.order_suggestion_ids(db, order.id), order_total(lines))


def _invalid_status(order: PurchaseOrder, action: str) -> Conflict:
    # Local to this module: it has its own error code and details.
    return Conflict(
        f"Purchase order {order.id} has status {order.status}: {action} is not allowed",
        code="INVALID_ORDER_STATUS",
        details={"id": order.id, "status": order.status},
    )


def _require_books(db: Session, lines: list[LineIn]) -> None:
    for index, line in enumerate(lines):
        if db.get(Book, line.book_id) is None:
            raise _indexed_not_found(f"book_id {line.book_id} does not exist", index, "book_id", line.book_id)


# Kept local instead of using ``require_active_branch`` of the branches service: that function looks the
# branch up and checks it in one step, but here other 404 checks (the supplier and the books in
# create/update, the line ids in receive) must run between the branch lookup and the "branch inactive"
# 409 (LIB-BR-04), so the lookup and the check are separate steps.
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
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise reference_not_found("supplier_id", supplier_id)
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    _require_books(db, lines)
    _check_branch_active(branch, "branch_id")  # LIB-BR-04: before all other 409 checks
    _check_supplier_active(supplier)

    order = PurchaseOrder(
        supplier_id=supplier_id, branch_id=branch_id, status=DRAFT, created_by=actor.id, created_at=now
    )
    db.add(order)
    db.flush()
    _add_lines(db, order, lines)
    _record(
        db,
        now,
        actor,
        "purchase_order_created",
        "purchase_order",
        order.id,
        {"supplier_id": supplier_id, "branch_id": branch_id, "lines": _lines_details(lines)},
    )
    return order


def _resolve_references(db: Session, fields: dict[str, Any]) -> tuple[Supplier | None, Branch | None]:
    """The supplier and the branch named in ``fields`` and the 404 checks of the references."""
    supplier = branch = None
    if "supplier_id" in fields:
        supplier = db.get(Supplier, fields["supplier_id"])
        if supplier is None:
            raise reference_not_found("supplier_id", fields["supplier_id"])
    if "branch_id" in fields:
        branch = db.get(Branch, fields["branch_id"])
        if branch is None:
            raise reference_not_found("branch_id", fields["branch_id"])
    if "lines" in fields:
        _require_books(db, fields["lines"])
    return supplier, branch


def _apply_scalar_changes(order: PurchaseOrder, fields: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Set the supplier and branch of ``fields`` on the order; returns the audit diff."""
    diff: dict[str, dict[str, Any]] = {}
    for name in ("supplier_id", "branch_id"):
        if name in fields:
            diff.update(changes({name: getattr(order, name)}, {name: fields[name]}))
            setattr(order, name, fields[name])
    return diff


def _replace_lines(db: Session, order: PurchaseOrder, new_lines: list[LineIn]) -> dict[str, Any] | None:
    """Replace all lines of the order; returns the audit entry of ``lines`` or ``None`` if unchanged."""
    old = _lines_details(order_lines(db, order.id))
    new = _lines_details(new_lines)
    db.execute(sa.delete(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order.id))
    db.flush()
    _add_lines(db, order, new_lines)
    suggestion_usage.on_order_lines_replaced(db, order.id, {ln.book_id for ln in new_lines})  # LIB-SUG-29
    return {"old": old, "new": new} if old != new else None


def update_order(
    db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder, fields: dict[str, Any]
) -> PurchaseOrder:
    """LIB-PUR-03. ``fields`` holds only the fields present in the request."""
    supplier, branch = _resolve_references(db, fields)
    if branch is not None:
        _check_branch_active(branch, "branch_id")  # LIB-BR-04: before all other 409 checks
    if order.status not in EDITABLE:
        raise _invalid_status(order, "editing")
    if supplier is not None:
        _check_supplier_active(supplier)

    diff = _apply_scalar_changes(order, fields)
    if "lines" in fields:
        lines_diff = _replace_lines(db, order, fields["lines"])
        if lines_diff is not None:
            diff["lines"] = lines_diff
    if diff:
        _record(db, now, actor, "purchase_order_updated", "purchase_order", order.id, diff)
    return order


# --- orders: status changes -------------------------------------------------------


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
    _record(
        db,
        now,
        actor,
        "purchase_order_submitted",
        "purchase_order",
        order.id,
        {"ordered_on": order.ordered_on.isoformat(), "lines": len(lines)},
    )
    return order


def cancel_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-05."""
    if order.status not in CANCELLABLE:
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
    _record(
        db,
        now,
        actor,
        "purchase_order_cancelled",
        "purchase_order",
        order.id,
        {"status": {"old": old, "new": CANCELLED}},
    )
    return order


# --- orders: receiving --------------------------------------------------------------


def _check_not_over_received(line: PurchaseOrderLine, requested: int) -> None:
    if line.received_quantity + requested > line.quantity:
        raise Conflict(
            f"Line {line.id} would receive more than the ordered quantity",
            code="RECEIVE_EXCEEDS_ORDERED",
            details={
                "line_id": line.id,
                "quantity": line.quantity,
                "received_quantity": line.received_quantity,
                "requested": requested,
            },
        )


def _check_distinct_barcodes(request_lines: list[ReceiveLineIn]) -> None:
    seen: set[str] = set()
    for received in request_lines:
        for barcode in received.barcodes:
            if barcode in seen:
                raise Conflict("The barcode is repeated in the request", details={"field": "barcodes", "value": barcode})
            seen.add(barcode)


def _validate_receipt(
    db: Session,
    order: PurchaseOrder,
    lines: dict[int, PurchaseOrderLine],
    request_lines: list[ReceiveLineIn],
) -> None:
    """All checks of a receipt, in the order of their errors; nothing is changed."""
    for index, received in enumerate(request_lines):
        if received.line_id not in lines:
            raise _indexed_not_found(
                f"line_id {received.line_id} is not a line of this order", index, "line_id", received.line_id
            )
    branch = db.get(Branch, order.branch_id)
    assert branch is not None
    _check_branch_active(branch, "branch_id")  # LIB-BR-04: before all other 409 checks
    if order.status not in RECEIVABLE:
        raise _invalid_status(order, "receive")
    for received in request_lines:
        _check_not_over_received(lines[received.line_id], len(received.barcodes))
    _check_distinct_barcodes(request_lines)


def _receive_line(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    order: PurchaseOrder,
    line: PurchaseOrderLine,
    received: ReceiveLineIn,
) -> list[dict[str, Any]]:
    """Create the copies of one line; returns their audit entries."""
    book = db.get(Book, line.book_id)
    assert book is not None
    # LIB-SUG-30: the suggestions of the order become available before the new copies are released.
    arriving = suggestion_usage.has_ordered(db, order.id, line.book_id)
    line_copies = []
    new_copies: list[dict[str, Any]] = []
    for barcode in received.barcodes:
        copy = add_copy(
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
        line_copies.append(copy)
        new_copies.append({"line_id": line.id, "copy_id": copy.id, "barcode": barcode})
    if arriving:
        suggestion_arrival.make_available(db, now, actor, holidays, order.id, line.book_id, [c.id for c in line_copies])
        for copy in line_copies:
            release_copy(db, copy, now, holidays, actor.id)
    line.received_quantity += len(received.barcodes)
    return new_copies


def _finish_receipt(
    db: Session,
    now: datetime.datetime,
    actor: User,
    order: PurchaseOrder,
    lines: dict[int, PurchaseOrderLine],
    new_copies: list[dict[str, Any]],
) -> None:
    """Set the status of the order after a receipt and write the audit record."""
    old = order.status
    fully_received = all(ln.received_quantity == ln.quantity for ln in lines.values())
    order.status = RECEIVED if fully_received else PARTIALLY_RECEIVED
    _record(
        db,
        now,
        actor,
        "purchase_order_received",
        "purchase_order",
        order.id,
        {"copies": new_copies, "status": {"old": old, "new": order.status}},
    )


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
    _validate_receipt(db, order, lines, request_lines)
    new_copies: list[dict[str, Any]] = []
    for received in request_lines:
        new_copies += _receive_line(db, now, actor, holidays, order, lines[received.line_id], received)
    _finish_receipt(db, now, actor, order, lines, new_copies)
    return order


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
