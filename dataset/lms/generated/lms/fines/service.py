"""Business logic of module 7: fees and payments (LIB-FEE-01 to LIB-FEE-11).

The implementation lives in ``balance`` (amounts and member balances), ``fees`` (creating and
waiving fees) and ``payments`` (recording and allocating payments). This module is the entry point
the other modules import from.
"""

from __future__ import annotations

from lms.fines.balance import (
    LATE_FEE_CAP,
    accrued_late_fee,
    accrued_late_fees,
    late_days_between,
    late_fee_amount,
    outstanding_fees,
)
from lms.fines.fees import LOST_PROCESSING_FEE, create_fee, get_fee_or_404, waive_fee
from lms.fines.payments import payment_allocations, record_payment

__all__ = [
    "LATE_FEE_CAP",
    "LOST_PROCESSING_FEE",
    "accrued_late_fee",
    "accrued_late_fees",
    "create_fee",
    "get_fee_or_404",
    "late_days_between",
    "late_fee_amount",
    "outstanding_fees",
    "payment_allocations",
    "record_payment",
    "waive_fee",
]
