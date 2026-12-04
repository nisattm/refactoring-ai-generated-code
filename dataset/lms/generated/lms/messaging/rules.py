"""Business values of announcements and message threads: limits, periods, text lengths, roles and reasons."""

from __future__ import annotations

from decimal import Decimal

from lms.messaging.models import CLOSE_INACTIVE, CLOSE_MEMBER_REQUEST, CLOSE_STAFF_REQUEST

# Limits and periods.
PIN_LIMIT = 3
THREAD_LIMIT = 3
DAILY_MESSAGE_LIMIT = 10
MAX_ANNOUNCEMENT_DAYS = 90
RESPONSE_WORKING_DAYS = 2
REOPEN_DAYS = 14
INACTIVE_DAYS = 14

# Rating of a closed thread.
RATING_MIN = 1
RATING_MAX = 5

# Text lengths (characters, after trimming).
TITLE_MAX_LENGTH = 200
BODY_MAX_LENGTH = 5000
SUBJECT_MAX_LENGTH = 200
MESSAGE_MAX_LENGTH = 2000

# User roles.
ROLE_MEMBER = "member"
ROLE_LIBRARIAN = "librarian"
ROLE_ADMIN = "admin"
# Roles a thread can be assigned to.
ASSIGNEE_ROLES = (ROLE_LIBRARIAN, ROLE_ADMIN)

# A closed thread can be reopened only if it was closed for one of these reasons.
REOPEN_ALLOWED_REASONS = (CLOSE_MEMBER_REQUEST, CLOSE_STAFF_REQUEST, CLOSE_INACTIVE)

# Rates and averages are given with one decimal place.
RATE_QUANTUM = Decimal("0.1")
