"""Login sessions: opening and revoking them."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import AuthSession
from lms.auth.tokens import hash_token


def open_session(db: Session, user_id: int, token: str, now: datetime.datetime, ttl_hours: int) -> AuthSession:
    """Store a new session for ``token`` and flush it so that its id is known."""
    auth_session = AuthSession(
        user_id=user_id,
        token_hash=hash_token(token),
        created_at=now,
        expires_at=now + datetime.timedelta(hours=ttl_hours),
    )
    db.add(auth_session)
    db.flush()
    return auth_session


def revoke_sessions(db: Session, user_id: int, now: datetime.datetime, *, except_id: int | None = None) -> None:
    stmt = (
        sa.update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if except_id is not None:
        stmt = stmt.where(AuthSession.id != except_id)
    db.execute(stmt)
