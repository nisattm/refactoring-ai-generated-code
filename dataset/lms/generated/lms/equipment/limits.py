"""Value ranges of equipment types and items (section 24.2).

Kept free of imports from other modules so that schemas and services can both use it.
"""

from __future__ import annotations

from decimal import Decimal

MIN_LATE_FEE = Decimal("0.50")
MAX_LATE_FEE = Decimal("50.00")
MIN_VALUE = Decimal("1.00")
MAX_VALUE = Decimal("100000.00")

MAX_OPEN_PER_MEMBER = 3
MAX_PERIOD_HOURS = 8
MAX_PERIOD_WORKING_DAYS = 10


def check_item_value(value: Decimal) -> Decimal:
    """The range of the ``value`` of an item."""
    if not MIN_VALUE <= value <= MAX_VALUE:
        raise ValueError("value must be between 1.00 and 100000.00")
    return value


def type_range_problems(
    period_unit: str | None, period: int | None, hourly_late_fee: Decimal | None, max_open: int | None
) -> list[dict[str, str]]:
    """The value rules of 24.2 for equipment types; ``None`` skips a field. Without a unit, the widest range applies."""
    problems: list[dict[str, str]] = []
    if period is not None:
        upper = MAX_PERIOD_HOURS if period_unit == "hours" else MAX_PERIOD_WORKING_DAYS
        if not 1 <= period <= upper:
            where = "hours" if period_unit == "hours" else "working_days"
            problems.append({"field": "period", "problem": f"period must be 1-{upper}" + (f" for {where}" if period_unit else "")})
    if hourly_late_fee is not None and not MIN_LATE_FEE <= hourly_late_fee <= MAX_LATE_FEE:
        problems.append({"field": "hourly_late_fee", "problem": "hourly_late_fee must be between 0.50 and 50.00"})
    if max_open is not None and not 1 <= max_open <= MAX_OPEN_PER_MEMBER:
        problems.append({"field": "max_open_per_member", "problem": "max_open_per_member must be 1-3"})
    return problems
