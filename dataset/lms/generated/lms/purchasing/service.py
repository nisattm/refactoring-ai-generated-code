"""Business logic of module 12: purchasing (LIB-PUR-01 to LIB-PUR-09).

The logic lives in ``suppliers``, ``orders`` and ``receiving``; this module is the single entry point used by the
API layer and by other modules.
"""

from __future__ import annotations

from lms.purchasing.orders import (
    cancel_order,
    create_order,
    get_order_or_404,
    order_list_stmt,
    order_lines,
    order_response,
    submit_order,
    update_order,
)
from lms.purchasing.receiving import receive_order
from lms.purchasing.suppliers import (
    create_supplier,
    get_supplier_or_404,
    supplier_list_stmt,
    update_supplier,
)

__all__ = [
    "cancel_order",
    "create_order",
    "create_supplier",
    "get_order_or_404",
    "get_supplier_or_404",
    "order_lines",
    "order_list_stmt",
    "order_response",
    "receive_order",
    "submit_order",
    "supplier_list_stmt",
    "update_order",
    "update_supplier",
]
