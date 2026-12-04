"""Business values of announcements and threads: limits, text lengths, rating range, roles, reasons and time spans."""

from __future__ import annotations

from decimal import Decimal

from lms.messaging.models import CLOSE_INACTIVE, CLOSE_MEMBER_REQUEST, CLOSE_STAFF_REQUEST

# Limits.
PIN_LIMIT = 3
THREAD_LIMIT = 3
DAILY_MESSAGE_LIMIT = 10

# Time spans.
MAX_ANNOUNCEMENT_DAYS = 90
RESPONSE_WORKING_DAYS = 2
REOPEN_DAYS = 14
INACTIVE_DAYS = 14

# Text lengths.
TITLE_MAX_LENGTH = 200
BODY_MAX_LENGTH = 5000
SUBJECT_MAX_LENGTH = 200
MESSAGE_MAX_LENGTH = 2000

# Rating of a closed thread.
RATING_MIN = 1
RATING_MAX = 5

# Roles.
MEMBER_ROLE = "member"
ASSIGNEE_ROLES = ("librarian", "admin")

# A closed thread can be reopened only when it was closed for one of these reasons.
REOPEN_REASONS = (CLOSE_MEMBER_REQUEST, CLOSE_STAFF_REQUEST, CLOSE_INACTIVE)

# Rates and averages are given with one decimal place.
ONE_DECIMAL = Decimal("0.1")
