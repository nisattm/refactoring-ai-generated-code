"""Request and response schemas of module 12 (section 18)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field, StrictBool, StrictInt, field_validator, model_validator
from pydantic_core import PydanticCustomError

from lms.catalog.schemas import check_barcode
from lms.core.money import ZERO, Money, format_amount
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime
from lms.members.schemas import check_email, check_phone
from lms.purchasing.models import PurchaseOrder, PurchaseOrderLine, Supplier

MAX_LINES = 50
MIN_UNIT_PRICE = Decimal("0.01")
MAX_UNIT_PRICE = Decimal("100000.00")

SupplierName = Annotated[str, Field(min_length=1, max_length=200)]


def _not_null(error_type: str, message: str) -> AfterValidator:
    """Reject an explicit ``null`` for a patch field that is typed ``X | None``.

    A patch field defaults to ``None`` meaning "absent"; an explicit ``null`` is
    reported like a value of the wrong type, as it would be for ``X``.
    """

    def check(value: Any) -> Any:
        if value is None:
            raise PydanticCustomError(error_type, message)
        return value

    return AfterValidator(check)


_NOT_NULL_STR = _not_null("string_type", "Input should be a valid string")
_NOT_NULL_BOOL = _not_null("bool_type", "Input should be a valid boolean")
_NOT_NULL_INT = _not_null("int_type", "Input should be a valid integer")
_NOT_NULL_LIST = _not_null("list_type", "Input should be a valid list")


class _SupplierChecks:
    @field_validator("email", check_fields=False)
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        return None if value is None else check_email(value)

    @field_validator("phone", check_fields=False)
    @classmethod
    def _phone(cls, value: str | None) -> str | None:
        return check_phone(value)


class SupplierCreateIn(_SupplierChecks, RequestModel):
    name: SupplierName
    email: str | None = None
    phone: str | None = None


class SupplierPatchIn(_SupplierChecks, RequestModel):
    """Any subset of the fields. ``email`` and ``phone`` may be ``null``; the others may not."""

    name: Annotated[SupplierName | None, _NOT_NULL_STR] = None
    email: str | None = None
    phone: str | None = None
    is_active: Annotated[StrictBool | None, _NOT_NULL_BOOL] = None


class SupplierOut(BaseModel):
    id: int
    name: str
    email: str | None
    phone: str | None
    is_active: bool


def supplier_out(supplier: Supplier) -> SupplierOut:
    return SupplierOut(
        id=supplier.id, name=supplier.name, email=supplier.email, phone=supplier.phone, is_active=supplier.is_active
    )


# --- orders -------------------------------------------------------------------


class LineIn(RequestModel):
    book_id: StrictInt
    quantity: Annotated[StrictInt, Field(ge=1, le=100)]
    unit_price: Money

    @field_validator("unit_price")
    @classmethod
    def _price(cls, value: Decimal) -> Decimal:
        if not MIN_UNIT_PRICE <= value <= MAX_UNIT_PRICE:
            raise ValueError("unit_price must be between 0.01 and 100000.00")
        return value


def _distinct_books(lines: list[LineIn]) -> list[LineIn]:
    if len({line.book_id for line in lines}) != len(lines):
        raise ValueError("a book may appear only once per order")
    return lines


Lines = Annotated[list[LineIn], Field(max_length=MAX_LINES), AfterValidator(_distinct_books)]


class OrderCreateIn(RequestModel):
    supplier_id: StrictInt
    branch_id: StrictInt
    lines: Lines = Field(default_factory=list)


class OrderPatchIn(RequestModel):
    """Any subset of the fields; none of them may be ``null``."""

    supplier_id: Annotated[StrictInt | None, _NOT_NULL_INT] = None
    branch_id: Annotated[StrictInt | None, _NOT_NULL_INT] = None
    lines: Annotated[Lines | None, _NOT_NULL_LIST] = None


class ReceiveLineIn(RequestModel):
    line_id: StrictInt
    barcodes: Annotated[list[str], Field(min_length=1)]

    @field_validator("barcodes")
    @classmethod
    def _barcodes(cls, value: list[str]) -> list[str]:
        return [check_barcode(v) for v in value]


class ReceiveIn(RequestModel):
    lines: Annotated[list[ReceiveLineIn], Field(min_length=1)]

    @model_validator(mode="after")
    def _distinct_lines(self) -> ReceiveIn:
        ids = [line.line_id for line in self.lines]
        if len(set(ids)) != len(ids):
            raise ValueError("lines must not repeat a line_id")
        return self


class LineOut(BaseModel):
    id: int
    book_id: int
    quantity: int
    unit_price: str
    received_quantity: int


class OrderOut(BaseModel):
    id: int
    supplier_id: int
    branch_id: int
    status: str
    lines: list[LineOut]
    created_by: int
    created_at: str
    ordered_on: str | None
    total: str


def line_out(line: PurchaseOrderLine) -> LineOut:
    return LineOut(
        id=line.id,
        book_id=line.book_id,
        quantity=line.quantity,
        unit_price=format_amount(line.unit_price),
        received_quantity=line.received_quantity,
    )


def _order_total(lines: list[PurchaseOrderLine]) -> Decimal:
    return sum((line.quantity * line.unit_price for line in lines), ZERO)


def _format_optional_date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value is not None else None


def order_out(order: PurchaseOrder, lines: list[PurchaseOrderLine]) -> OrderOut:
    return OrderOut(
        id=order.id,
        supplier_id=order.supplier_id,
        branch_id=order.branch_id,
        status=order.status,
        lines=[line_out(line) for line in lines],
        created_by=order.created_by,
        created_at=format_datetime(order.created_at),
        ordered_on=_format_optional_date(order.ordered_on),
        total=format_amount(_order_total(lines)),
    )
