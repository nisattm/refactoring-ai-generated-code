"""Constants and counting rules of printing and copying: prices, limits, time windows and sheet counting."""

from __future__ import annotations

import datetime
from decimal import Decimal

# --- prices and free pages ------------------------------------------------------------------

FREE_PAGES = {"student": 100, "academic": 300, "staff": 300, "guest": 0}
PRICE_BW = Decimal("0.50")
PRICE_COLOR = Decimal("2.00")
PACK_PAGES = 50
PACK_PRICE = Decimal("20.00")

# --- limits ---------------------------------------------------------------------------------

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
MAX_TITLE_LENGTH = 100
MAX_NAME_LENGTH = 200  # of a printer name
MIN_REASON_LENGTH = 5
MAX_REASON_LENGTH = 200
PRINTER_CODE_PATTERN = r"PR-[0-9]{3}"  # "PR-" followed by 3 ASCII digits

# --- windows --------------------------------------------------------------------------------

FAIL_WINDOW_HOURS = 24  # a printed job can be reported as failed this long after its release
QUEUE_EXPIRY_HOURS = 24  # a queued job expires this long after its submission
FAIL_WINDOW = datetime.timedelta(hours=FAIL_WINDOW_HOURS)
QUEUE_EXPIRY = datetime.timedelta(hours=QUEUE_EXPIRY_HOURS)

# --- reasons --------------------------------------------------------------------------------

FAILED_WAIVE_REASON = "Failed print"


def sheets_of(pages: int, copies: int, duplex: bool) -> int:
    """Sheets of paper for a job: ``pages × copies``; with duplex ``ceil(pages / 2) × copies``."""
    return ((pages + 1) // 2 if duplex else pages) * copies


def free_pages_of(membership_type: str) -> int:
    return FREE_PAGES[membership_type]
