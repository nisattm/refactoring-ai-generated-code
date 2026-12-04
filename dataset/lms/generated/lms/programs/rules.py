"""Business numbers of the reading programs: points, limits, program length, debt and reward, and the limits of the
request fields. They are collected here so that the other files of the package hold no magic numbers."""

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

#: A member reaches silver (gold) with this many times the goal of the program; bronze is the goal itself.
SILVER_FACTOR = 2
GOLD_FACTOR = 3

# --- limits -------------------------------------------------------------------------------------

MANUAL_ENTRY_LIMIT = 3
PROGRAM_LIMIT = 3
MAX_FEATURED = 30
TOP_BOOKS = 3
REMINDER_DAYS = 3

# --- program length -----------------------------------------------------------------------------

MIN_DAYS = 13
MAX_DAYS = 120

# --- debt and reward ----------------------------------------------------------------------------

DEBT_BLOCK = Decimal("50.00")
MAX_REWARD = Decimal("50.00")
REWARD_REASON = "Reading program reward"

# --- limits of the request fields ---------------------------------------------------------------

NAME_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 1000
NOTE_MAX_LENGTH = 200
GOAL_MIN = 1
GOAL_MAX = 50
MAX_PARTICIPANTS_MIN = 1
MAX_PARTICIPANTS_MAX = 1000
