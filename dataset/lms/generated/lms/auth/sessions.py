"""Session tokens: hashing and revocation (LIB-AUTH-07)."""

from __future__ import annotations

import datetime
import hashlib

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import AuthSession


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def revoke_sessions(db: Session, user_id: int, now: datetime.datetime, *, except_id: int | None = None) -> None:
    """Revoke all open sessions of a user, optionally keeping one."""
    stmt = (
        sa.update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if except_id is not None:
        stmt = stmt.where(AuthSession.id != except_id)
    db.execute(stmt)
