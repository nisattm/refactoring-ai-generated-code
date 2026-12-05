"""Business logic of module 10: reports (LIB-REP-01 to LIB-REP-05).

The report queries live in ``loans``, ``monthly`` and ``inventory``, the CSV rendering in ``csv_export``.
This module is the entry point used by the API layer and the data export.
"""

from __future__ import annotations

from lms.reports.csv_export import to_csv
from lms.reports.inventory import STATUS_ORDER, inventory
from lms.reports.loans import most_borrowed, overdue_items, overdue_total
from lms.reports.monthly import month_range, monthly_summary

__all__ = [
    "STATUS_ORDER",
    "inventory",
    "month_range",
    "monthly_summary",
    "most_borrowed",
    "overdue_items",
    "overdue_total",
    "to_csv",
]
