"""Purchasing endpoints (section 18.2)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import OrderId, SupplierId, now_of, patch_fields, settings_of
from lms.auth.deps import StaffOnly
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate
from lms.purchasing import service
from lms.purchasing.schemas import (
    OrderCreateIn,
    OrderOut,
    OrderPatchIn,
    ReceiveIn,
    SupplierCreateIn,
    SupplierOut,
    SupplierPatchIn,
    order_out,
    supplier_out,
)

if TYPE_CHECKING:
    from lms.purchasing.models import PurchaseOrder

router = APIRouter(tags=["purchasing"])

# Query-parameter types. The status values must equal the order statuses of the purchasing service.
OrderStatus = Literal["draft", "ordered", "partially_received", "received", "cancelled"]


def _order_response(db: Session, order: PurchaseOrder) -> OrderOut:
    return order_out(order, service.order_lines(db, order.id))


# --- suppliers ----------------------------------------------------------------------


@router.post("/suppliers", response_model=SupplierOut, status_code=201)
def create_supplier(body: SupplierCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> SupplierOut:
    now = now_of(request)
    return supplier_out(
        service.create_supplier(db, now, staff.user, name=body.name, email=body.email, phone=body.phone)
    )


@router.get("/suppliers", response_model=Page[SupplierOut])
def list_suppliers(
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    q: Annotated[str | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
) -> Page[SupplierOut]:
    return paginate(db, service.supplier_list_stmt(q, is_active), page, supplier_out)


@router.get("/suppliers/{supplier_id}", response_model=SupplierOut)
def get_supplier(supplier_id: SupplierId, db: SessionDep, _: StaffOnly) -> SupplierOut:
    return supplier_out(service.get_supplier_or_404(db, supplier_id))


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut)
def update_supplier(
    supplier_id: SupplierId, body: SupplierPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> SupplierOut:
    now = now_of(request)
    supplier = service.get_supplier_or_404(db, supplier_id)
    return supplier_out(service.update_supplier(db, now, staff.user, supplier, patch_fields(body)))


# --- purchase orders ----------------------------------------------------------------


@router.post("/purchase-orders", response_model=OrderOut, status_code=201)
def create_order(body: OrderCreateIn, request: Request, db: SessionDep, staff: StaffOnly) -> OrderOut:
    now = now_of(request)
    order = service.create_order(
        db, now, staff.user, supplier_id=body.supplier_id, branch_id=body.branch_id, lines=body.lines
    )
    return _order_response(db, order)


@router.get("/purchase-orders", response_model=Page[OrderOut])
def list_orders(
    db: SessionDep,
    _: StaffOnly,
    page: PageDep,
    status: Annotated[OrderStatus | None, Query()] = None,
    supplier_id: Annotated[int | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
) -> Page[OrderOut]:
    stmt = service.order_list_stmt(status=status, supplier_id=supplier_id, branch_id=branch_id)
    return paginate(db, stmt, page, lambda order: _order_response(db, order))


@router.get("/purchase-orders/{order_id}", response_model=OrderOut)
def get_order(order_id: OrderId, db: SessionDep, _: StaffOnly) -> OrderOut:
    return _order_response(db, service.get_order_or_404(db, order_id))


@router.patch("/purchase-orders/{order_id}", response_model=OrderOut)
def update_order(
    order_id: OrderId, body: OrderPatchIn, request: Request, db: SessionDep, staff: StaffOnly
) -> OrderOut:
    now = now_of(request)
    order = service.get_order_or_404(db, order_id)
    return _order_response(db, service.update_order(db, now, staff.user, order, patch_fields(body)))


@router.post("/purchase-orders/{order_id}/submit", response_model=OrderOut)
def submit_order(order_id: OrderId, request: Request, db: SessionDep, staff: StaffOnly) -> OrderOut:
    now = now_of(request)
    return _order_response(db, service.submit_order(db, now, staff.user, service.get_order_or_404(db, order_id)))


@router.post("/purchase-orders/{order_id}/cancel", response_model=OrderOut)
def cancel_order(order_id: OrderId, request: Request, db: SessionDep, staff: StaffOnly) -> OrderOut:
    now = now_of(request)
    return _order_response(db, service.cancel_order(db, now, staff.user, service.get_order_or_404(db, order_id)))


@router.post("/purchase-orders/{order_id}/receive", response_model=OrderOut)
def receive_order(
    order_id: OrderId, body: ReceiveIn, request: Request, db: SessionDep, staff: StaffOnly
) -> OrderOut:
    now = now_of(request)
    order = service.get_order_or_404(db, order_id)
    received = service.receive_order(db, now, staff.user, settings_of(request).holidays, order, body.lines)
    return _order_response(db, received)
