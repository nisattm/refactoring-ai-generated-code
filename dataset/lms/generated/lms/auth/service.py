"""Business logic of module 2 (sections 6.2 to 6.4).

The code lives in ``login``, ``account`` and ``user_admin``; this module is the single entry point used
by the API layer.
"""

from __future__ import annotations

from lms.auth.account import change_password, logout
from lms.auth.login import login
from lms.auth.user_admin import create_user, get_user_or_404, reset_password, update_user

__all__ = [
    "change_password",
    "create_user",
    "get_user_or_404",
    "login",
    "logout",
    "reset_password",
    "update_user",
]
