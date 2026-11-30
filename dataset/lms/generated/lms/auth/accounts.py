"""Own account (logout, password change) and user management (LIB-AUTH-16 to LIB-AUTH-23)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes
from lms.auth.events import record_user_event
from lms.auth.login import invalid_credentials
from lms.auth.models import AuthSession, User
from lms.auth.passwords import hash_password, verify_password
from lms.auth.sessions import revoke_sessions
from lms.core.errors import Conflict, NotFound
from lms.core.text import normalize

# Fields of a user patch that are plain attribute changes; ``is_active`` has side effects of its own.
_DESCRIPTIVE_FIELDS = ("full_name", "role")


# --- own account ------------------------------------------------------------


def logout(db: Session, now: datetime.datetime, user: User, auth_session: AuthSession) -> None:
    auth_session.revoked_at = now
    record_user_event(db, now, "logout", user.id, actor_id=user.id, details={"session_id": auth_session.id})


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
    record_user_event(db, now, "password_changed", user.id, actor_id=user.id)


# --- user management --------------------------------------------------------


def create_user(db: Session, now: datetime.datetime, actor: User, email: str, full_name: str, role: str, password: str) -> User:
    if db.scalar(sa.select(User.id).where(User.email_key == normalize(email))) is not None:
        raise Conflict("A user with this e-mail address already exists", details={"field": "email"})
    user = User.new(
        email=email, full_name=full_name, role=role, password_hash=hash_password(password), created_at=now
    )
    db.add(user)
    db.flush()
    record_user_event(
        db,
        now,
        "user_created",
        user.id,
        actor_id=actor.id,
        details={"email": email, "full_name": full_name, "role": role},
    )
    return user


def get_user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound(f"User {user_id} does not exist", details={"resource": "user", "id": user_id})
    return user


def _check_update_allowed(db: Session, actor: User, user: User, new_role: object, new_active: object) -> None:
    if new_role is not None and user.role == "member":
        raise Conflict("The role of a member user cannot be changed", code="ROLE_CHANGE_NOT_ALLOWED")

    loses_admin = user.role == "admin" and user.is_active and (
        (new_role is not None and new_role != "admin") or new_active is False
    )
    if loses_admin:
        other_admins = db.scalar(
            sa.select(sa.func.count()).select_from(User).where(User.role == "admin", User.is_active, User.id != user.id)
        )
        if not other_admins:
            raise Conflict("There must be at least one active administrator", code="LAST_ADMIN")
    if new_active is False and user.id == actor.id:
        raise Conflict("Administrators cannot deactivate their own account", code="CANNOT_DEACTIVATE_SELF")


def _apply_descriptive_changes(db: Session, now: datetime.datetime, actor: User, user: User, fields: dict[str, object]) -> None:
    wanted = {name: value for name, value in fields.items() if name in _DESCRIPTIVE_FIELDS}
    diff = changes({name: getattr(user, name) for name in wanted}, wanted)
    for name, value in wanted.items():
        setattr(user, name, value)
    if diff:
        record_user_event(db, now, "user_updated", user.id, actor_id=actor.id, details=diff)


def _set_active(db: Session, now: datetime.datetime, actor: User, user: User, active: bool) -> None:
    was_active = user.is_active
    user.is_active = active
    if active:
        user.locked_until = None
        user.failed_login_count = 0
    else:
        revoke_sessions(db, user.id, now)
    if was_active != active:
        record_user_event(
            db,
            now,
            "user_activated" if active else "user_deactivated",
            user.id,
            actor_id=actor.id,
            details={"is_active": {"old": was_active, "new": active}},
        )


def update_user(db: Session, now: datetime.datetime, actor: User, user: User, fields: dict[str, object]) -> User:
    """LIB-AUTH-20 to LIB-AUTH-22. ``fields`` holds only the fields present in the request."""
    new_active = fields.get("is_active")
    _check_update_allowed(db, actor, user, fields.get("role"), new_active)
    _apply_descriptive_changes(db, now, actor, user, fields)
    if new_active is not None:
        _set_active(db, now, actor, user, bool(new_active))
    return user


def reset_password(db: Session, now: datetime.datetime, actor: User, user: User, new_password: str) -> None:
    """LIB-AUTH-23."""
    user.password_hash = hash_password(new_password)
    user.locked_until = None
    user.failed_login_count = 0
    revoke_sessions(db, user.id, now)
    record_user_event(db, now, "password_reset", user.id, actor_id=actor.id)
