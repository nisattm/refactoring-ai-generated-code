"""Business logic of module 2: login, sessions and user management (sections 6.2 to 6.4)."""

from __future__ import annotations

import datetime
import functools
import secrets
from typing import Any, NoReturn

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.errors import AccountDisabled, AccountLocked, invalid_credentials
from lms.auth.models import AuthSession, User
from lms.auth.passwords import hash_password, verify_password
from lms.auth.tokens import hash_token
from lms.core.errors import ApiError, Conflict, NotFound
from lms.core.settings import Settings
from lms.core.text import normalize
from lms.core.timeutil import format_datetime

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
TOKEN_BYTES = 32
# Verified against when the e-mail is unknown, so that both failures take about the same time.
DUMMY_PASSWORD = "dummy-password-1"


@functools.lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """Hash of ``DUMMY_PASSWORD``, computed on first use (hashing is slow and must not run at import)."""
    return hash_password(DUMMY_PASSWORD)


# --- helpers ----------------------------------------------------------------


def _commit_and_raise(db: Session, error: ApiError) -> NoReturn:
    db.commit()
    raise error


def _record_user_event(
    db: Session,
    now: datetime.datetime,
    event: str,
    *,
    user_id: int | None,
    actor_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Write an audit entry whose entity is a user."""
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor_id,
        entity_type="user",
        entity_id=user_id,
        details=details,
    )


def clean_email(email: str) -> str:
    """The e-mail as it is stored: trimmed and lower-case."""
    return email.strip().lower()


def new_user(
    now: datetime.datetime, *, email: str, full_name: str, role: str, password: str
) -> User:
    """An active user that is not yet added to a session. ``email`` is stored as given."""
    return User(
        email=email,
        email_key=normalize(email),
        full_name=full_name,
        role=role,
        password_hash=hash_password(password),
        is_active=True,
        failed_login_count=0,
        created_at=now,
    )


# --- sessions ---------------------------------------------------------------


def revoke_sessions(db: Session, user_id: int, now: datetime.datetime, *, except_id: int | None = None) -> None:
    stmt = (
        sa.update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if except_id is not None:
        stmt = stmt.where(AuthSession.id != except_id)
    db.execute(stmt)


# --- login ------------------------------------------------------------------


def _failed_login(db: Session, now: datetime.datetime, user: User | None, email: str, reason: str) -> None:
    _record_user_event(
        db,
        now,
        "login_failed",
        user_id=user.id if user else None,
        details={"email": email, "reason": reason},
    )


def _find_login_user(db: Session, now: datetime.datetime, email: str, password: str) -> User:
    """The user with this e-mail. An unknown e-mail is a failed login."""
    user = db.scalar(sa.select(User).where(User.email_key == normalize(email)))
    if user is None:
        verify_password(password, _dummy_hash())
        _failed_login(db, now, None, email, "unknown_email")
        _commit_and_raise(db, invalid_credentials())
    return user


def _check_not_locked(db: Session, now: datetime.datetime, user: User, email: str) -> None:
    if user.locked_until is not None and now < user.locked_until:
        _failed_login(db, now, user, email, "account_locked")
        _commit_and_raise(
            db,
            AccountLocked(
                "Account is locked because of too many failed logins",
                details={"locked_until": format_datetime(user.locked_until)},
            ),
        )


def _check_password(db: Session, now: datetime.datetime, user: User, email: str, password: str) -> None:
    """A wrong password counts as a failed login and locks the account after ``MAX_FAILED_LOGINS``."""
    if verify_password(password, user.password_hash):
        return
    user.failed_login_count += 1
    _failed_login(db, now, user, email, "wrong_password")
    if user.failed_login_count >= MAX_FAILED_LOGINS:
        user.locked_until = now + datetime.timedelta(minutes=LOCK_MINUTES)
        user.failed_login_count = 0
        _record_user_event(
            db,
            now,
            "account_locked",
            user_id=user.id,
            details={"locked_until": format_datetime(user.locked_until)},
        )
    _commit_and_raise(db, invalid_credentials())


def _check_active(db: Session, now: datetime.datetime, user: User, email: str) -> None:
    if not user.is_active:
        _failed_login(db, now, user, email, "account_disabled")
        _commit_and_raise(db, AccountDisabled("Account is disabled"))


def _issue_session(
    db: Session, settings: Settings, now: datetime.datetime, user: User
) -> tuple[str, AuthSession]:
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
    _record_user_event(
        db,
        now,
        "login_succeeded",
        user_id=user.id,
        actor_id=user.id,
        details={"email": user.email, "session_id": auth_session.id},
    )
    return token, auth_session


def login(db: Session, settings: Settings, now: datetime.datetime, email: str, password: str) -> tuple[str, AuthSession, User]:
    """LIB-AUTH-06 to LIB-AUTH-11.

    A failed login keeps its changes (LIB-TECH-08): the changes are committed before the error is raised.
    """
    email = clean_email(email)
    user = _find_login_user(db, now, email, password)
    _check_not_locked(db, now, user, email)
    _check_password(db, now, user, email, password)
    _check_active(db, now, user, email)
    token, auth_session = _issue_session(db, settings, now, user)
    return token, auth_session, user


# --- own account ------------------------------------------------------------


def logout(db: Session, now: datetime.datetime, user: User, auth_session: AuthSession) -> None:
    auth_session.revoked_at = now
    _record_user_event(db, now, "logout", user_id=user.id, actor_id=user.id, details={"session_id": auth_session.id})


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
    _record_user_event(db, now, "password_changed", user_id=user.id, actor_id=user.id)


# --- user management --------------------------------------------------------


def create_user(db: Session, now: datetime.datetime, actor: User, email: str, full_name: str, role: str, password: str) -> User:
    if db.scalar(sa.select(User.id).where(User.email_key == normalize(email))) is not None:
        raise Conflict("A user with this e-mail address already exists", details={"field": "email"})
    user = new_user(now, email=email, full_name=full_name, role=role, password=password)
    db.add(user)
    db.flush()
    _record_user_event(
        db,
        now,
        "user_created",
        user_id=user.id,
        actor_id=actor.id,
        details={"email": email, "full_name": full_name, "role": role},
    )
    return user


def get_user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound(f"User {user_id} does not exist", details={"resource": "user", "id": user_id})
    return user


def _check_role_change(user: User, new_role: object) -> None:
    if new_role is not None and user.role == "member":
        raise Conflict("The role of a member user cannot be changed", code="ROLE_CHANGE_NOT_ALLOWED")


def _check_last_admin(db: Session, user: User, new_role: object, new_active: object) -> None:
    """An active administrator may not lose the role or be deactivated if no other active one remains."""
    loses_admin = user.role == "admin" and user.is_active and (
        (new_role is not None and new_role != "admin") or new_active is False
    )
    if not loses_admin:
        return
    other_admins = db.scalar(
        sa.select(sa.func.count()).select_from(User).where(User.role == "admin", User.is_active, User.id != user.id)
    )
    if not other_admins:
        raise Conflict("There must be at least one active administrator", code="LAST_ADMIN")


def _check_self_deactivation(actor: User, user: User, new_active: object) -> None:
    if new_active is False and user.id == actor.id:
        raise Conflict("Administrators cannot deactivate their own account", code="CANNOT_DEACTIVATE_SELF")


def _apply_descriptive_fields(
    db: Session, now: datetime.datetime, actor: User, user: User, fields: dict[str, object]
) -> None:
    descriptive = {k: v for k, v in fields.items() if k in ("full_name", "role")}
    diff = changes({k: getattr(user, k) for k in descriptive}, descriptive)
    for name, value in descriptive.items():
        setattr(user, name, value)
    if diff:
        _record_user_event(db, now, "user_updated", user_id=user.id, actor_id=actor.id, details=diff)


def _apply_active_flag(db: Session, now: datetime.datetime, actor: User, user: User, new_active: object) -> None:
    if new_active is None:
        return
    was_active = user.is_active
    user.is_active = bool(new_active)
    if new_active:
        user.locked_until = None
        user.failed_login_count = 0
    else:
        revoke_sessions(db, user.id, now)
    if was_active != user.is_active:
        _record_user_event(
            db,
            now,
            "user_activated" if new_active else "user_deactivated",
            user_id=user.id,
            actor_id=actor.id,
            details={"is_active": {"old": was_active, "new": user.is_active}},
        )


def update_user(db: Session, now: datetime.datetime, actor: User, user: User, fields: dict[str, object]) -> User:
    """LIB-AUTH-20 to LIB-AUTH-22. ``fields`` holds only the fields present in the request."""
    new_role = fields.get("role")
    new_active = fields.get("is_active")

    _check_role_change(user, new_role)
    _check_last_admin(db, user, new_role, new_active)
    _check_self_deactivation(actor, user, new_active)

    _apply_descriptive_fields(db, now, actor, user, fields)
    _apply_active_flag(db, now, actor, user, new_active)
    return user


def reset_password(db: Session, now: datetime.datetime, actor: User, user: User, new_password: str) -> None:
    """LIB-AUTH-23."""
    user.password_hash = hash_password(new_password)
    user.locked_until = None
    user.failed_login_count = 0
    revoke_sessions(db, user.id, now)
    _record_user_event(db, now, "password_reset", user_id=user.id, actor_id=actor.id)
