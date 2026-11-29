"""Login (LIB-AUTH-06 to LIB-AUTH-11)."""

from __future__ import annotations

import datetime
from typing import NoReturn

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.audit_events import record_user_event
from lms.auth.errors import AccountDisabled, AccountLocked, invalid_credentials
from lms.auth.models import AuthSession, User
from lms.auth.passwords import hash_password, verify_password
from lms.auth.sessions import open_session
from lms.auth.tokens import new_token
from lms.core.errors import ApiError
from lms.core.settings import Settings
from lms.core.text import normalize
from lms.core.timeutil import format_datetime

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15

# Verified against when the e-mail is unknown, so that both failures take about the same time.
_DUMMY_HASH = hash_password("dummy-password-1")


def _commit_and_raise(db: Session, error: ApiError) -> NoReturn:
    """A failed login keeps its changes (LIB-TECH-08): commit them before the error is raised."""
    db.commit()
    raise error


def _record_failure(db: Session, now: datetime.datetime, user: User | None, email: str, reason: str) -> None:
    record_user_event(
        db,
        now,
        "login_failed",
        user_id=user.id if user else None,
        details={"email": email, "reason": reason},
    )


def _reject_unknown_email(db: Session, now: datetime.datetime, email: str, password: str) -> NoReturn:
    verify_password(password, _DUMMY_HASH)
    _record_failure(db, now, None, email, "unknown_email")
    _commit_and_raise(db, invalid_credentials())


def _reject_locked(db: Session, now: datetime.datetime, user: User, email: str) -> NoReturn:
    assert user.locked_until is not None
    _record_failure(db, now, user, email, "account_locked")
    _commit_and_raise(
        db,
        AccountLocked(
            "Account is locked because of too many failed logins",
            details={"locked_until": format_datetime(user.locked_until)},
        ),
    )


def _reject_wrong_password(db: Session, now: datetime.datetime, user: User, email: str) -> NoReturn:
    user.failed_login_count += 1
    _record_failure(db, now, user, email, "wrong_password")
    if user.failed_login_count >= MAX_FAILED_LOGINS:
        user.locked_until = now + datetime.timedelta(minutes=LOCK_MINUTES)
        user.failed_login_count = 0
        record_user_event(
            db,
            now,
            "account_locked",
            user_id=user.id,
            details={"locked_until": format_datetime(user.locked_until)},
        )
    _commit_and_raise(db, invalid_credentials())


def _reject_disabled(db: Session, now: datetime.datetime, user: User, email: str) -> NoReturn:
    _record_failure(db, now, user, email, "account_disabled")
    _commit_and_raise(db, AccountDisabled("Account is disabled"))


def login(
    db: Session, settings: Settings, now: datetime.datetime, email: str, password: str
) -> tuple[str, AuthSession, User]:
    """Check the credentials and open a session. Returns the token, its session and the user."""
    email = email.strip().lower()
    user = db.scalar(sa.select(User).where(User.email_key == normalize(email)))
    if user is None:
        _reject_unknown_email(db, now, email, password)
    if user.locked_until is not None and now < user.locked_until:
        _reject_locked(db, now, user, email)
    if not verify_password(password, user.password_hash):
        _reject_wrong_password(db, now, user, email)
    if not user.is_active:
        _reject_disabled(db, now, user, email)

    token = new_token()
    auth_session = open_session(db, user.id, token, now, settings.token_ttl_hours)
    user.failed_login_count = 0
    user.last_login_at = now
    record_user_event(
        db,
        now,
        "login_succeeded",
        user_id=user.id,
        actor_user_id=user.id,
        details={"email": user.email, "session_id": auth_session.id},
    )
    return token, auth_session, user
