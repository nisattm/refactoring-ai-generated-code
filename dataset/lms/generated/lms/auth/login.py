"""Login, logout and own-password change (sections 6.2 and 6.3)."""

from __future__ import annotations

import datetime
import secrets
from typing import NoReturn

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import AuthSession, User
from lms.auth.passwords import hash_password, verify_password
from lms.auth.tokens import hash_token, revoke_sessions
from lms.core.errors import ApiError, Conflict, Forbidden
from lms.core.settings import Settings
from lms.core.text import normalize
from lms.core.timeutil import format_datetime

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
TOKEN_BYTES = 32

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


def _failed_login(db: Session, now: datetime.datetime, user: User | None, email: str, reason: str) -> None:
    record(
        db,
        at=now,
        event="login_failed",
        entity_type="user",
        entity_id=user.id if user else None,
        details={"email": email, "reason": reason},
    )


def _register_wrong_password(db: Session, now: datetime.datetime, user: User, email: str) -> None:
    """Count the failure and lock the account once the limit is reached (LIB-AUTH-09, LIB-AUTH-10)."""
    user.failed_login_count += 1
    _failed_login(db, now, user, email, "wrong_password")
    if user.failed_login_count >= MAX_FAILED_LOGINS:
        user.locked_until = now + datetime.timedelta(minutes=LOCK_MINUTES)
        user.failed_login_count = 0
        record(
            db,
            at=now,
            event="account_locked",
            entity_type="user",
            entity_id=user.id,
            details={"locked_until": format_datetime(user.locked_until)},
        )


def login(db: Session, settings: Settings, now: datetime.datetime, email: str, password: str) -> tuple[str, AuthSession, User]:
    """LIB-AUTH-06 to LIB-AUTH-11.

    A failed login keeps its changes (LIB-TECH-08): the changes are committed before the error is raised.
    """
    email = email.strip().lower()
    user = db.scalar(sa.select(User).where(User.email_key == normalize(email)))
    if user is None:
        verify_password(password, _DUMMY_HASH)
        _failed_login(db, now, None, email, "unknown_email")
        _commit_and_raise(db, invalid_credentials())
    assert user is not None

    if user.locked_until is not None and now < user.locked_until:
        _failed_login(db, now, user, email, "account_locked")
        _commit_and_raise(
            db,
            _AccountLocked(
                "Account is locked because of too many failed logins",
                details={"locked_until": format_datetime(user.locked_until)},
            ),
        )

    if not verify_password(password, user.password_hash):
        _register_wrong_password(db, now, user, email)
        _commit_and_raise(db, invalid_credentials())

    if not user.is_active:
        _failed_login(db, now, user, email, "account_disabled")
        _commit_and_raise(db, _AccountDisabled("Account is disabled"))

    token = secrets.token_urlsafe(TOKEN_BYTES)
    auth_session = AuthSession(
        user_id=user.id,
        token_hash=hash_token(token),
        created_at=now,
        expires_at=now + datetime.timedelta(hours=settings.token_ttl_hours),
    )
    db.add(auth_session)
    user.failed_login_count = 0
    user.last_login_at = now
    db.flush()
    record(
        db,
        at=now,
        event="login_succeeded",
        actor_user_id=user.id,
        entity_type="user",
        entity_id=user.id,
        details={"email": user.email, "session_id": auth_session.id},
    )
    return token, auth_session, user


def logout(db: Session, now: datetime.datetime, user: User, auth_session: AuthSession) -> None:
    auth_session.revoked_at = now
    record(
        db,
        at=now,
        event="logout",
        actor_user_id=user.id,
        entity_type="user",
        entity_id=user.id,
        details={"session_id": auth_session.id},
    )


def change_password(
    db: Session, now: datetime.datetime, user: User, auth_session: AuthSession, current: str, new: str
) -> None:
    """LIB-AUTH-16. ``new`` has already passed the password policy."""
    if not verify_password(current, user.password_hash):
        raise invalid_credentials()
    if verify_password(new, user.password_hash):
        raise Conflict("The new password must differ from the current password", code="PASSWORD_UNCHANGED")
    user.password_hash = hash_password(new)
    revoke_sessions(db, user.id, now, except_id=auth_session.id)
    record(db, at=now, event="password_changed", actor_user_id=user.id, entity_type="user", entity_id=user.id)
