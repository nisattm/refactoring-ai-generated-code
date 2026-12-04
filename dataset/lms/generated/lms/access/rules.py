"""Fixed values of member cards and building access: card fees, ban length, day passes, settings
defaults, report range and the card number format."""

from __future__ import annotations

from decimal import Decimal

# --- card number format: "LC" followed by the card id padded to 8 digits -----------------------

CARD_NO_PREFIX = "LC"
CARD_NO_DIGITS = 8

# --- card fees: a replacement for a lost or damaged card; repeated replacements cost more -------

CARD_FEES = {"lost": Decimal("25.00"), "damaged": Decimal("10.00")}
REPEAT_FEE = Decimal("50.00")
REPEAT_REPLACEMENTS = 3
REPEAT_WINDOW_DAYS = 365

# --- bans ---------------------------------------------------------------------------------------

MAX_BAN_DAYS = 365
BAN_LENGTH_TEXT = f"at most {MAX_BAN_DAYS} days"

# --- branch settings: defaults of a branch without a settings record and the allowed ranges -----

DEFAULT_CAPACITY: int | None = None
DEFAULT_GUEST_ENTRY = True
DEFAULT_DAY_PASSES = True
DEFAULT_DAY_PASS_PRICE = Decimal("5.00")
MAX_CAPACITY = 5000

# --- day passes ---------------------------------------------------------------------------------

DAY_PASS_LIMIT = 50
MIN_DAY_PASS_PRICE = Decimal("0.00")
MAX_DAY_PASS_PRICE = Decimal("100.00")

# --- reports ------------------------------------------------------------------------------------

MAX_REPORT_DAYS = 365
