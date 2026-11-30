"""Login (LIB-AUTH-06 to LIB-AUTH-11)."""

from __future__ import annotations

import datetime
from typing import NoReturn

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.events import record_user_event
from lms.auth.models import AuthSession, User
from lms.auth.passwords import hash_password, verify_password
from lms.auth.sessions import open_session
from lms.core.errors import ApiError, Forbidden
from lms.core.settings import Settings
from lms.core.text import normalize
from lms.core.timeutil import format_datetime

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15

INVALID_CREDENTIALS_MESSAGE = "Invalid e-mail or password"

# Verified against when the e-mail is unknown, so that both failures take about the same time.
_DUMMY_HASH = hash_password("dummy-password-1")


class _InvalidCredentials(ApiError):
    status_code = 401
    code = "INVALID_CREDENTIALS"


class _AccountLocked(Forbidden):
    code = "ACCOUNT_LOCKED"


class _AccountDisabled(Forbidden):
    code = "ACCOUNT_DISABLED"


def invalid_credentials() -> ApiError:
    return _InvalidCredentials(INVALID_CREDENTIALS_MESSAGE)


def _commit_and_raise(db: Session, error: ApiError) -> NoReturn:
    db.commit()
    raise error


def _record_failure(db: Session, now: datetime.datetime, user: User | None, email: str, reason: str) -> None:
    record_user_event(
        db, now, "login_failed", user.id if user else None, details={"email": email, "reason": reason}
    )


def _register_wrong_password(db: Session, now: datetime.datetime, user: User) -> None:
    """Count the failure and lock the account when the limit is reached (LIB-AUTH-09, LIB-AUTH-10)."""
    user.failed_login_count += 1
    if user.failed_login_count >= MAX_FAILED_LOGINS:
        user.locked_until = now + datetime.timedelta(minutes=LOCK_MINUTES)
        user.failed_login_count = 0
        record_user_event(
            db, now, "account_locked", user.id, details={"locked_until": format_datetime(user.locked_until)}
        )


def login(db: Session, settings: Settings, now: datetime.datetime, email: str, password: str) -> tuple[str, AuthSession, User]:
    """LIB-AUTH-06 to LIB-AUTH-11.

    A failed login keeps its changes (LIB-TECH-08): the changes are committed before the error is raised.
    """
    email = email.strip().lower()
    user = db.scalar(sa.select(User).where(User.email_key == normalize(email)))
    if user is None:
        verify_password(password, _DUMMY_HASH)
        _record_failure(db, now, None, email, "unknown_email")
        _commit_and_raise(db, invalid_credentials())

    if user.locked_until is not None and now < user.locked_until:
        _record_failure(db, now, user, email, "account_locked")
        _commit_and_raise(
            db,
            _AccountLocked(
                "Account is locked because of too many failed logins",
                details={"locked_until": format_datetime(user.locked_until)},
            ),
        )

    if not verify_password(password, user.password_hash):
        _record_failure(db, now, user, email, "wrong_password")
        _register_wrong_password(db, now, user)
        _commit_and_raise(db, invalid_credentials())

    if not user.is_active:
        _record_failure(db, now, user, email, "account_disabled")
        _commit_and_raise(db, _AccountDisabled("Account is disabled"))

    ttl = datetime.timedelta(hours=settings.token_ttl_hours)
    token, auth_session = open_session(db, user, now, ttl)
    user.failed_login_count = 0
    user.last_login_at = now
    db.flush()
    record_user_event(
        db,
        now,
        "login_succeeded",
        user.id,
        actor_id=user.id,
        details={"email": user.email, "session_id": auth_session.id},
    )
    return token, auth_session, user
