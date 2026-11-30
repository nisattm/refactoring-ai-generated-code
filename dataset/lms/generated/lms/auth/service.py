"""Business logic of module 2: login, sessions and user management (sections 6.2 to 6.4).

The logic lives in ``login``, ``accounts`` and ``sessions``; this module is the entry point used by the API layer.
"""

from __future__ import annotations

from lms.auth.accounts import (
    change_password,
    create_user,
    get_user_or_404,
    logout,
    reset_password,
    update_user,
)
from lms.auth.login import invalid_credentials, login
from lms.auth.sessions import revoke_sessions

__all__ = [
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
