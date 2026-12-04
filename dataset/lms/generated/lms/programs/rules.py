"""Business numbers of the reading programs: points, limits, program length, debt, reward and request limits."""

from __future__ import annotations

from decimal import Decimal

# --- points -------------------------------------------------------------------------------------

POINTS_ON_TIME = 10
POINTS_LATE = 5
POINTS_MANUAL = 10
POINTS_EVENT = 15
POINTS_FEATURED = 5
POINTS_WEEKLY_BONUS = 10
BONUS_WEEKS = 3

# --- levels -------------------------------------------------------------------------------------

# A level is reached with this multiple of the goal books (bronze: the goal itself).
SILVER_FACTOR = 2
GOLD_FACTOR = 3

# --- limits -------------------------------------------------------------------------------------

MANUAL_ENTRY_LIMIT = 3
PROGRAM_LIMIT = 3
REMINDER_DAYS = 3
TOP_BOOKS = 3

# --- program length -----------------------------------------------------------------------------

MIN_DAYS = 13
MAX_DAYS = 120
MAX_FEATURED = 30

# --- debt ---------------------------------------------------------------------------------------

DEBT_BLOCK = Decimal("50.00")

# --- reward -------------------------------------------------------------------------------------

MAX_REWARD = Decimal("50.00")
REWARD_REASON = "Reading program reward"

# --- request limits -----------------------------------------------------------------------------

NAME_MIN_LENGTH = 1
NAME_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 1000
NOTE_MAX_LENGTH = 200
GOAL_MIN = 1
GOAL_MAX = 50
MAX_PARTICIPANTS_MIN = 1
MAX_PARTICIPANTS_MAX = 1000
