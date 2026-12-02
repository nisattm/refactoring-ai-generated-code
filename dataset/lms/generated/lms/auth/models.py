"""User and session models (section 6.1)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from lms.auth.passwords import hash_password
from lms.core.db import Base
from lms.core.text import normalize
from lms.core.timeutil import TZDateTime


def clean_email(email: str) -> str:
    """The stored form of an e-mail typed by a person: trimmed and lower-cased."""
    return email.strip().lower()


class User(Base):
    __tablename__ = "users"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(sa.String(254))
    # Normalized e-mail (LIB-COM-30): the uniqueness key.
    email_key: Mapped[str] = mapped_column(sa.String(254), unique=True)
    full_name: Mapped[str] = mapped_column(sa.String(200))
    role: Mapped[str] = mapped_column(sa.String(20))
    password_hash: Mapped[str] = mapped_column(sa.String(300))
    is_active: Mapped[bool] = mapped_column(default=True)
    failed_login_count: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
    # Link to the member record (module 3); set only for role ``member``.
    member_id: Mapped[int | None] = mapped_column(default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    last_login_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)


def new_user(*, email: str, full_name: str, role: str, password: str, created_at: datetime.datetime) -> User:
    """An active user with a hashed password and the uniqueness key derived from ``email``."""
    return User(
        email=email,
        email_key=normalize(email),
        full_name=full_name,
        role=role,
        password_hash=hash_password(password),
        is_active=True,
        failed_login_count=0,
        created_at=created_at,
    )


class AuthSession(Base):
    """A login session. Only the SHA-256 digest of the token is stored (LIB-AUTH-07)."""

    __tablename__ = "sessions"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(sa.ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True)
    created_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    expires_at: Mapped[datetime.datetime] = mapped_column(TZDateTime)
    revoked_at: Mapped[datetime.datetime | None] = mapped_column(TZDateTime, default=None)
