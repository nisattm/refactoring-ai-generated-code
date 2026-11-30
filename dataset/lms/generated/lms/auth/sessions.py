"""Login sessions: creation and revocation."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import AuthSession, User
from lms.auth.tokens import hash_token, new_token


def open_session(db: Session, user: User, now: datetime.datetime, ttl: datetime.timedelta) -> tuple[str, AuthSession]:
    """Add a session for ``user`` and return the plain token (never stored) with the session."""
    token = new_token()
    auth_session = AuthSession(user_id=user.id, token_hash=hash_token(token), created_at=now, expires_at=now + ttl)
    db.add(auth_session)
    return token, auth_session


def revoke_sessions(db: Session, user_id: int, now: datetime.datetime, *, except_id: int | None = None) -> None:
    stmt = (
        sa.update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if except_id is not None:
        stmt = stmt.where(AuthSession.id != except_id)
    db.execute(stmt)
