"""Actions of a user on their own account: logout and password change (section 6.3)."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from lms.auth.audit_events import record_user_event
from lms.auth.errors import invalid_credentials
from lms.auth.models import AuthSession, User
from lms.auth.passwords import hash_password, verify_password
from lms.auth.sessions import revoke_sessions
from lms.core.errors import Conflict


def logout(db: Session, now: datetime.datetime, user: User, auth_session: AuthSession) -> None:
    auth_session.revoked_at = now
    record_user_event(
        db, now, "logout", user_id=user.id, actor_user_id=user.id, details={"session_id": auth_session.id}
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
    record_user_event(db, now, "password_changed", user_id=user.id, actor_user_id=user.id)
