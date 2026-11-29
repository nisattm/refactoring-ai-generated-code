"""Business logic of module 2 (sections 6.2 to 6.4).

The code lives in ``login``, ``account``, ``user_admin`` and ``sessions``; this module is the single
entry point used by the API layer.
"""

from __future__ import annotations

from lms.auth.account import change_password, logout
from lms.auth.errors import invalid_credentials
from lms.auth.login import LOCK_MINUTES, MAX_FAILED_LOGINS, login
from lms.auth.sessions import revoke_sessions
from lms.auth.user_admin import create_user, get_user_or_404, reset_password, update_user

__all__ = [
    "LOCK_MINUTES",
    "MAX_FAILED_LOGINS",
    "change_password",
    "create_user",
    "get_user_or_404",
    "invalid_credentials",
    "login",
    "logout",
    "reset_password",
    "revoke_sessions",
    "update_user",
]
