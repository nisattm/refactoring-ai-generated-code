"""Construction of user records, shared by user management and the bootstrap administrator."""

from __future__ import annotations

import datetime

from lms.auth.models import User
from lms.auth.passwords import hash_password
from lms.core.text import normalize


def canonical_email(email: str) -> str:
    """The e-mail address as it is stored (LIB-COM-17)."""
    return email.strip().lower()


def email_key(email: str) -> str:
    """The case-insensitive uniqueness key of an e-mail address (LIB-COM-30)."""
    return normalize(email)


def new_user(email: str, full_name: str, role: str, password: str, now: datetime.datetime) -> User:
    return User(
        email=email,
        email_key=email_key(email),
        full_name=full_name,
        role=role,
        password_hash=hash_password(password),
        is_active=True,
        failed_login_count=0,
        created_at=now,
    )
