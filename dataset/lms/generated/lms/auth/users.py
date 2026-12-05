"""User management by administrators (section 6.4)."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.auth.passwords import hash_password
from lms.auth.tokens import revoke_sessions
from lms.core.errors import Conflict, NotFound
from lms.core.text import normalize

DESCRIPTIVE_FIELDS = ("full_name", "role")


def create_user(db: Session, now: datetime.datetime, actor: User, email: str, full_name: str, role: str, password: str) -> User:
    key = normalize(email)
    if db.scalar(sa.select(User.id).where(User.email_key == key)) is not None:
        raise Conflict("A user with this e-mail address already exists", details={"field": "email"})
    user = User(
        email=email,
        email_key=key,
        full_name=full_name,
        role=role,
        password_hash=hash_password(password),
        is_active=True,
        failed_login_count=0,
        created_at=now,
    )
    db.add(user)
    db.flush()
    record(
        db,
        at=now,
        event="user_created",
        actor_user_id=actor.id,
        entity_type="user",
        entity_id=user.id,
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


def _release_deactivated_user(db: Session, now: datetime.datetime, actor: User, user: User) -> None:
    """Let the other modules release what the user holds (LIB-STF-06, LIB-STF-48, LIB-MSG-36)."""
    from lms.messaging.usage import on_user_deactivated as release_threads
    from lms.staff.profiles import on_user_deactivated

    on_user_deactivated(db, now, actor, user)
    release_threads(db, user.id)


def _apply_descriptive_fields(
    db: Session, now: datetime.datetime, actor: User, user: User, fields: dict[str, object]
) -> None:
    descriptive = {k: v for k, v in fields.items() if k in DESCRIPTIVE_FIELDS}
    diff = changes({k: getattr(user, k) for k in descriptive}, descriptive)
    for name, value in descriptive.items():
        setattr(user, name, value)
    if diff:
        record(
            db, at=now, event="user_updated", actor_user_id=actor.id, entity_type="user", entity_id=user.id, details=diff
        )


def _apply_active_flag(db: Session, now: datetime.datetime, actor: User, user: User, new_active: bool) -> None:
    was_active = user.is_active
    user.is_active = bool(new_active)
    if new_active:
        user.locked_until = None
        user.failed_login_count = 0
    else:
        revoke_sessions(db, user.id, now)
    if was_active != user.is_active:
        record(
            db,
            at=now,
            event="user_activated" if new_active else "user_deactivated",
            actor_user_id=actor.id,
            entity_type="user",
            entity_id=user.id,
            details={"is_active": {"old": was_active, "new": user.is_active}},
        )


def update_user(db: Session, now: datetime.datetime, actor: User, user: User, fields: dict[str, object]) -> User:
    """LIB-AUTH-20 to LIB-AUTH-22. ``fields`` holds only the fields present in the request."""
    new_role = fields.get("role")
    new_active = fields.get("is_active")

    _check_update_allowed(db, actor, user, new_role, new_active)
    if new_active is False and user.is_active:
        _release_deactivated_user(db, now, actor, user)
    _apply_descriptive_fields(db, now, actor, user, fields)
    if new_active is not None:
        _apply_active_flag(db, now, actor, user, bool(new_active))
    return user


def reset_password(db: Session, now: datetime.datetime, actor: User, user: User, new_password: str) -> None:
    """LIB-AUTH-23."""
    user.password_hash = hash_password(new_password)
    user.locked_until = None
    user.failed_login_count = 0
    revoke_sessions(db, user.id, now)
    record(db, at=now, event="password_reset", actor_user_id=actor.id, entity_type="user", entity_id=user.id)
