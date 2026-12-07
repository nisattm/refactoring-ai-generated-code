"""Shared helpers to canonicalise e-mail addresses and to build ``User`` rows."""

from __future__ import annotations

import datetime

from lms.auth.models import User
from lms.auth.passwords import hash_password
from lms.core.text import normalize


def canonical_email(email: str) -> str:
    """Trimmed, lower-case e-mail address as it is stored (LIB-COM-17)."""
    return email.strip().lower()


def email_key(email: str) -> str:
    """Uniqueness and login key of an e-mail address (LIB-COM-30)."""
    return normalize(canonical_email(email))


def build_user(
    *, email: str, full_name: str, role: str, password: str, created_at: datetime.datetime
) -> User:
    """A new, active user with a hashed password. The caller adds it to the session."""
    return User(
        email=email,
        email_key=email_key(email),
        full_name=full_name,
        role=role,
        password_hash=hash_password(password),
        is_active=True,
        failed_login_count=0,
        created_at=created_at,
    )
