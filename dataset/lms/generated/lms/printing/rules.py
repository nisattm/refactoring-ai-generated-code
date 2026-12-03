"""Constants and counting rules of printing: prices, limits, time windows and reasons."""

from __future__ import annotations

import datetime
from decimal import Decimal

# --- prices and free pages ---------------------------------------------------------------------

FREE_PAGES = {"student": 100, "academic": 300, "staff": 300, "guest": 0}  # per month, by membership type
PRICE_BW = Decimal("0.50")  # per black-and-white page
PRICE_COLOR = Decimal("2.00")  # per color page
PACK_PAGES = 50
PACK_PRICE = Decimal("20.00")
DEBT_BLOCK = Decimal("50.00")  # a charged job is refused when the debt plus its amount reaches this

# --- limits ------------------------------------------------------------------------------------

PACK_LIMIT = 4  # packs with pages left per member
QUEUE_LIMIT = 3  # queued jobs per member
DAILY_PAGE_LIMIT = 200  # printed plus queued pages per member and day
MAX_PAPER = 5000  # sheets a printer holds
LOW_PAPER = 100  # a printer with fewer sheets is flagged as low on paper
MAX_REPORT_DAYS = 365

MIN_PAGES = 1
MAX_PAGES = 500
MIN_COPIES = 1
MAX_COPIES = 20
MAX_TITLE_LENGTH = 100
MAX_NAME_LENGTH = 200  # name of a printer
PRINTER_CODE_PATTERN = r"^PR-[0-9]{3}$"  # "PR-" followed by 3 digits

# --- time windows ------------------------------------------------------------------------------

FAIL_WINDOW_HOURS = 24
QUEUE_EXPIRY_HOURS = 24
FAIL_WINDOW = datetime.timedelta(hours=FAIL_WINDOW_HOURS)  # a printed job can be reported as failed this long
QUEUE_EXPIRY = datetime.timedelta(hours=QUEUE_EXPIRY_HOURS)  # a queued job expires after this long

# --- reasons -----------------------------------------------------------------------------------

FAILED_WAIVE_REASON = "Failed print"
MIN_REASON_LENGTH = 5  # reason of a failed print
MAX_REASON_LENGTH = 200


def sheets_of(pages: int, copies: int, duplex: bool) -> int:
    """Sheets of paper: ``pages × copies``; with duplex ``ceil(pages / 2) × copies``."""
    return ((pages + 1) // 2 if duplex else pages) * copies


def free_pages_of(membership_type: str) -> int:
    return FREE_PAGES[membership_type]
