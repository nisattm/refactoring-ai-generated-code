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
    STATUS_CANCELLED,
    STATUS_DRAFT,
    STATUS_ORDERED,
    STATUS_PARTIALLY_RECEIVED,
    STATUS_RECEIVED,
    PurchaseOrder,
    PurchaseOrderLine,
    Supplier,
)
from lms.purchasing.schemas import LineIn, OrderOut, ReceiveLineIn, order_out
from lms.suggestions import arrival as suggestion_arrival
from lms.suggestions import usage as suggestion_usage

_CANCELLABLE_STATUSES = (STATUS_DRAFT, STATUS_ORDERED)
_RECEIVABLE_STATUSES = (STATUS_ORDERED, STATUS_PARTIALLY_RECEIVED)


# --- suppliers ------------------------------------------------------------------


def get_supplier_or_404(db: Session, supplier_id: int) -> Supplier:
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise NotFound(f"Supplier {supplier_id} does not exist", details={"resource": "supplier", "id": supplier_id})
    return supplier


def _name_fields(name: str) -> dict[str, str]:
    """The ``name`` and its normalized ``name_key`` (LIB-COM-30)."""
    return {"name": name, "name_key": normalize(name)}


def _check_unique_name(db: Session, name: str, *, own_id: int | None = None) -> None:
    stmt = sa.select(Supplier.id).where(Supplier.name_key == normalize(name))
    if own_id is not None:
        stmt = stmt.where(Supplier.id != own_id)
    if db.scalar(stmt) is not None:
        raise Conflict("A supplier with this name already exists", details={"field": "name"})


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


def create_supplier(
    db: Session, now: datetime.datetime, actor: User, *, name: str, email: str | None, phone: str | None
) -> Supplier:
    """LIB-PUR-01."""
    _check_unique_name(db, name)
    supplier = Supplier(**_name_fields(name), email=email, phone=phone, is_active=True)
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
    if fields.get("is_active") is False:  # LIB-PRE-32
        job_ids = open_job_ids_of_supplier(db, supplier.id)
        if job_ids:
            raise Conflict(
                "The supplier has open repair jobs", code="SUPPLIER_HAS_JOBS", details={"job_ids": job_ids}
            )
    updates = fields
    if "name" in fields:
        _check_unique_name(db, fields["name"], own_id=supplier.id)
        updates = {**fields, **_name_fields(fields["name"])}
    diff = changes({name: getattr(supplier, name) for name in fields}, fields)
    for name, value in updates.items():
        setattr(supplier, name, value)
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


def _invalid_status(order: PurchaseOrder, action: str) -> Conflict:
    return Conflict(
        f"Purchase order {order.id} has status {order.status}: {action} is not allowed",
        code="INVALID_ORDER_STATUS",
        details={"id": order.id, "status": order.status},
    )


def _branch_inactive(branch: Branch, field: str) -> Conflict:
    return Conflict(
        f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": field, "id": branch.id}
    )


def _supplier_inactive(supplier: Supplier) -> Conflict:
    return Conflict("The supplier is inactive", code="SUPPLIER_INACTIVE", details={"id": supplier.id})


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


def _require_books(db: Session, lines: list[LineIn]) -> None:
    for index, line in enumerate(lines):
        if db.get(Book, line.book_id) is None:
            raise NotFound(
                f"book_id {line.book_id} does not exist",
                details={"field": f"lines[{index}].book_id", "id": line.book_id},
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
    if not branch.is_active:  # LIB-BR-04: before all other 409 checks
        raise _branch_inactive(branch, "branch_id")
    if not supplier.is_active:
        raise _supplier_inactive(supplier)

    order = PurchaseOrder(
        supplier_id=supplier_id, branch_id=branch_id, status=STATUS_DRAFT, created_by=actor.id, created_at=now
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


def _resolve_references(db: Session, fields: dict[str, Any]) -> tuple[Supplier | None, Branch | None]:
    """The supplier and branch named in ``fields`` (404 if missing), or ``None`` if absent."""
    supplier = _load_supplier(db, fields["supplier_id"]) if "supplier_id" in fields else None
    branch = _load_branch(db, fields["branch_id"]) if "branch_id" in fields else None
    return supplier, branch


def _check_editable(order: PurchaseOrder, supplier: Supplier | None, branch: Branch | None) -> None:
    """The 409 checks of an edit, in order: branch inactive, order status, supplier inactive."""
    if branch is not None and not branch.is_active:  # LIB-BR-04: before all other 409 checks
        raise _branch_inactive(branch, "branch_id")
    if order.status != STATUS_DRAFT:
        raise _invalid_status(order, "editing")
    if supplier is not None and not supplier.is_active:
        raise _supplier_inactive(supplier)


def _replace_lines(db: Session, order: PurchaseOrder, lines: list[LineIn]) -> dict[str, Any] | None:
    """Replace all lines of the order. Returns the audit diff of the lines, or ``None`` if unchanged."""
    old = _lines_details(order_lines(db, order.id))
    new = _lines_details(lines)
    db.execute(sa.delete(PurchaseOrderLine).where(PurchaseOrderLine.order_id == order.id))
    db.flush()
    _add_lines(db, order, lines)
    suggestion_usage.on_order_lines_replaced(db, order.id, {ln.book_id for ln in lines})  # LIB-SUG-29
    return {"old": old, "new": new} if old != new else None


def update_order(
    db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder, fields: dict[str, Any]
) -> PurchaseOrder:
    """LIB-PUR-03. ``fields`` holds only the fields present in the request."""
    supplier, branch = _resolve_references(db, fields)
    if "lines" in fields:
        _require_books(db, fields["lines"])
    _check_editable(order, supplier, branch)

    diff: dict[str, Any] = {}
    for name in ("supplier_id", "branch_id"):
        if name in fields:
            diff.update(changes({name: getattr(order, name)}, {name: fields[name]}))
            setattr(order, name, fields[name])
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
    if order.status != STATUS_DRAFT:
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
    order.status = STATUS_ORDERED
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
    if order.status not in _CANCELLABLE_STATUSES:
        raise _invalid_status(order, "cancel")
    if db.scalar(sa.select(DigitalLicense.id).where(DigitalLicense.order_id == order.id).limit(1)) is not None:
        raise Conflict(  # LIB-DIG-06
            f"Purchase order {order.id} is referenced by a digital license",
            code="ORDER_HAS_LICENSE",
            details={"id": order.id},
        )
    old = order.status
    order.status = STATUS_CANCELLED
    suggestion_usage.on_order_cancelled(db, order.id)  # LIB-SUG-29
    _record_order_event(
        db, now, actor, order, "purchase_order_cancelled", {"status": {"old": old, "new": STATUS_CANCELLED}}
    )
    return order


# --- orders: receiving ------------------------------------------------------------


def _resolve_request_lines(
    lines: dict[int, PurchaseOrderLine], request_lines: list[ReceiveLineIn]
) -> None:
    """404 for a ``line_id`` that is not a line of the order."""
    for index, received in enumerate(request_lines):
        if received.line_id not in lines:
            raise NotFound(
                f"line_id {received.line_id} is not a line of this order",
                details={"field": f"lines[{index}].line_id", "id": received.line_id},
            )


def _check_receivable(
    db: Session,
    order: PurchaseOrder,
    lines: dict[int, PurchaseOrderLine],
    request_lines: list[ReceiveLineIn],
) -> None:
    """409 checks: branch active, order status, quantities."""
    branch = _load_branch(db, order.branch_id)
    if not branch.is_active:  # LIB-BR-04: before all other 409 checks
        raise _branch_inactive(branch, "branch_id")
    if order.status not in _RECEIVABLE_STATUSES:
        raise _invalid_status(order, "receive")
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


def _check_unique_barcodes(request_lines: list[ReceiveLineIn]) -> None:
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
    """Create the copies of one line; returns their audit entries."""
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
    return [{"line_id": line.id, "copy_id": copy.id, "barcode": barcode} for copy, barcode in zip(copies, barcodes)]


def _update_order_status(order: PurchaseOrder, lines: dict[int, PurchaseOrderLine]) -> None:
    all_received = all(ln.received_quantity == ln.quantity for ln in lines.values())
    order.status = STATUS_RECEIVED if all_received else STATUS_PARTIALLY_RECEIVED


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
    _resolve_request_lines(lines, request_lines)
    _check_receivable(db, order, lines, request_lines)
    _check_unique_barcodes(request_lines)

    new_copies: list[dict[str, Any]] = []
    for received in request_lines:
        new_copies += _receive_line(db, now, actor, holidays, order, lines[received.line_id], received.barcodes)

    old = order.status
    _update_order_status(order, lines)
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
    filters = (
        (PurchaseOrder.status, status),
        (PurchaseOrder.supplier_id, supplier_id),
        (PurchaseOrder.branch_id, branch_id),
    )
    for column, value in filters:
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt
