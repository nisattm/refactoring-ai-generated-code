"""Constants of the access package: card fees and number format, scan directions, settings defaults,
ban length, day pass limits and report limits."""

from __future__ import annotations

from decimal import Decimal

# --- cards ----------------------------------------------------------------------------------------

# Fee for a replacement card, by the reason the previous card ended.
CARD_FEES = {"lost": Decimal("25.00"), "damaged": Decimal("10.00")}
# From the third replacement within the window the repeat fee is charged instead.
REPEAT_FEE = Decimal("50.00")
REPEAT_REPLACEMENTS = 3
REPEAT_WINDOW_DAYS = 365
# A card number is the prefix followed by the card id padded to this many digits, e.g. ``LC00000042``.
CARD_NO_PREFIX = "LC"
CARD_NO_DIGITS = 8

# --- gate scans -----------------------------------------------------------------------------------

DIRECTION_IN = "in"
DIRECTION_OUT = "out"
DIRECTIONS = (DIRECTION_IN, DIRECTION_OUT)
RESULT_ENTERED = "entered"
RESULT_LEFT = "left"

# --- access settings --------------------------------------------------------------------------------

# A branch without a settings record has these values.
DEFAULT_CAPACITY: int | None = None
DEFAULT_GUEST_ENTRY = True
DEFAULT_DAY_PASSES = True
DEFAULT_DAY_PASS_PRICE = Decimal("5.00")
MAX_CAPACITY = 5000

# --- bans -----------------------------------------------------------------------------------------

MAX_BAN_DAYS = 365
BAN_LENGTH_TEXT = f"at most {MAX_BAN_DAYS} days"

# --- day passes -----------------------------------------------------------------------------------

DAY_PASS_LIMIT = 50  # passes a branch may sell for one day
MIN_DAY_PASS_PRICE = Decimal("0.00")
MAX_DAY_PASS_PRICE = Decimal("100.00")

# --- reports --------------------------------------------------------------------------------------

MAX_REPORT_DAYS = 365
MINUTES_STEP = Decimal("0.1")  # the average visit length is rounded to one decimal
