"""Number formatting shared by the announcement statistics and the messaging report."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def format_tenths(value: Decimal) -> str:
    """``value`` rounded half up to one decimal place, as a plain string."""
    return format(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP), "f")
