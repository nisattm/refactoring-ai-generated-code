"""Purchase orders: lookup, create, edit, submit, cancel and list (LIB-PUR-02 to LIB-PUR-05, LIB-PUR-09)."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Book
from lms.core.errors import Conflict, NotFound, reference_not_found
from lms.core.money import format_amount
from lms.digital.models import DigitalLicense
from lms.donations.usage import pending_book_ids
from lms.purchasing.models import PurchaseOrder, PurchaseOrderLine, Supplier
from lms.purchasing.schemas import LineIn, OrderOut, order_out
from lms.purchasing.suppliers import check_supplier_active
from lms.suggestions import usage as suggestion_usage

# --- helpers --------------------------------------------------------------------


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


def invalid_status(order: PurchaseOrder, action: str) -> Conflict:
    return Conflict(
        f"Purchase order {order.id} has status {order.status}: {action} is not allowed",
        code="INVALID_ORDER_STATUS",
        details={"id": order.id, "status": order.status},
    )


def check_branch_active(branch: Branch) -> None:
    """LIB-BR-04: this check comes before all other 409 checks."""
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive",
            code="BRANCH_INACTIVE",
            details={"field": "branch_id", "id": branch.id},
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


# --- create and edit --------------------------------------------------------------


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
    check_branch_active(branch)
    check_supplier_active(supplier)

    order = PurchaseOrder(
        supplier_id=supplier_id, branch_id=branch_id, status="draft", created_by=actor.id, created_at=now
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


def _replace_lines(db: Session, order: PurchaseOrder, lines: list[LineIn]) -> dict[str, Any]:
    """Replace all lines of a draft order; returns the audit diff entry (empty if nothing changed)."""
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
        check_branch_active(branch)
    if order.status != "draft":
        raise invalid_status(order, "editing")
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
        _record_order_event(db, now, actor, order, "purchase_order_updated", diff)
    return order


# --- status changes -----------------------------------------------------------------


def submit_order(db: Session, now: datetime.datetime, actor: User, order: PurchaseOrder) -> PurchaseOrder:
    """LIB-PUR-04."""
    if order.status != "draft":
        raise invalid_status(order, "submit")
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
    order.status = "ordered"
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
    if order.status not in ("draft", "ordered"):
        raise invalid_status(order, "cancel")
    if db.scalar(sa.select(DigitalLicense.id).where(DigitalLicense.order_id == order.id).limit(1)) is not None:
        raise Conflict(  # LIB-DIG-06
            f"Purchase order {order.id} is referenced by a digital license",
            code="ORDER_HAS_LICENSE",
            details={"id": order.id},
        )
    old = order.status
    order.status = "cancelled"
    suggestion_usage.on_order_cancelled(db, order.id)  # LIB-SUG-29
    _record_order_event(
        db, now, actor, order, "purchase_order_cancelled", {"status": {"old": old, "new": "cancelled"}}
    )
    return order


# --- list ---------------------------------------------------------------------------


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
