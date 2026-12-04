"""Business values of the messaging package: limits, time windows, text lengths, ratings, roles and rounding."""

from __future__ import annotations

from decimal import Decimal

from lms.messaging.models import CLOSE_INACTIVE, CLOSE_MEMBER_REQUEST, CLOSE_STAFF_REQUEST

# --- limits and time windows --------------------------------------------------------------------

PIN_LIMIT = 3
THREAD_LIMIT = 3
DAILY_MESSAGE_LIMIT = 10
MAX_ANNOUNCEMENT_DAYS = 90
RESPONSE_WORKING_DAYS = 2
REOPEN_DAYS = 14
INACTIVE_DAYS = 14

# --- text lengths and ratings -------------------------------------------------------------------

TITLE_MAX_LENGTH = 200
BODY_MAX_LENGTH = 5000
SUBJECT_MAX_LENGTH = 200
MESSAGE_MAX_LENGTH = 2000

RATING_MIN = 1
RATING_MAX = 5

# --- roles and reasons --------------------------------------------------------------------------

MEMBER_ROLE = "member"
ASSIGNEE_ROLES = ("librarian", "admin")
# A closed thread can only be reopened when it was closed for one of these reasons.
REOPEN_REASONS = (CLOSE_MEMBER_REQUEST, CLOSE_STAFF_REQUEST, CLOSE_INACTIVE)

# --- rounding -----------------------------------------------------------------------------------

# Rates and averages are given with one decimal place.
ONE_DECIMAL = Decimal("0.1")
