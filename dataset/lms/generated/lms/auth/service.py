"""Business logic of module 2 (sections 6.2 to 6.4): the entry points used by the API layer.

The implementation lives in ``login`` (login, logout, own password), ``users`` (user management)
and ``tokens`` (session tokens).
"""

from __future__ import annotations

from lms.auth.login import change_password, invalid_credentials, login, logout
from lms.auth.tokens import revoke_sessions
from lms.auth.users import create_user, get_user_or_404, reset_password, update_user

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
