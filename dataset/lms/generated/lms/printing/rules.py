"""Constants and counting rules of printing: prices, limits, time windows, reasons and the page count of a job."""

from __future__ import annotations

import datetime
import re
from decimal import Decimal

# --- prices and free pages -------------------------------------------------------------------

FREE_PAGES = {"student": 100, "academic": 300, "staff": 300, "guest": 0}
PRICE_BW = Decimal("0.50")
PRICE_COLOR = Decimal("2.00")
PACK_PAGES = 50
PACK_PRICE = Decimal("20.00")

# --- limits ----------------------------------------------------------------------------------

PACK_LIMIT = 4
QUEUE_LIMIT = 3
DAILY_PAGE_LIMIT = 200
MAX_PAPER = 5000
LOW_PAPER = 100
DEBT_BLOCK = Decimal("50.00")
MAX_REPORT_DAYS = 365

MIN_PAGES = 1
MAX_PAGES = 500
MIN_COPIES = 1
MAX_COPIES = 20
TITLE_MAX_LENGTH = 100
MIN_REFILL_SHEETS = 1
REASON_MIN_LENGTH = 5
REASON_MAX_LENGTH = 200

# A printer code is "PR-" followed by three ASCII digits; match it with ``fullmatch``.
PRINTER_CODE_PATTERN = re.compile(r"PR-[0-9]{3}")

# --- windows ---------------------------------------------------------------------------------

FAIL_WINDOW_HOURS = 24
QUEUE_EXPIRY_HOURS = 24
FAIL_WINDOW = datetime.timedelta(hours=FAIL_WINDOW_HOURS)
QUEUE_EXPIRY = datetime.timedelta(hours=QUEUE_EXPIRY_HOURS)

# --- reasons ---------------------------------------------------------------------------------

FAILED_WAIVE_REASON = "Failed print"


def sheets_of(pages: int, copies: int, duplex: bool) -> int:
    """Sheets of paper of a job: ``pages × copies``; with duplex ``ceil(pages / 2) × copies``."""
    return ((pages + 1) // 2 if duplex else pages) * copies


def free_pages_of(membership_type: str) -> int:
    return FREE_PAGES[membership_type]
