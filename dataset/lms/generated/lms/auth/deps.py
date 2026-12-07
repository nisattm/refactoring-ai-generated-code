"""Authentication and role checks as FastAPI dependencies (LIB-AUTH-12, LIB-AUTH-24)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Annotated

import sqlalchemy as sa
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from lms.auth.models import AuthSession, User
from lms.auth.tokens import hash_token  # also importable from here
from lms.core.clock import local_now
from lms.core.db import SessionDep
from lms.core.errors import Forbidden, Unauthenticated
from lms.core.settings import Settings

INVALID_TOKEN_MESSAGE = "Invalid or revoked token"


@dataclasses.dataclass
class Principal:
    """The authenticated user and the session of the token that was used."""

    user: User
    session: AuthSession


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header is None:
        return None
    parts = header.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1]


def _find_session(db: Session, token: str) -> AuthSession:
    """The session of ``token``; unknown and revoked tokens are rejected."""
    auth_session = db.scalar(sa.select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
    if auth_session is None or auth_session.revoked_at is not None:
        raise Unauthenticated(INVALID_TOKEN_MESSAGE)
    return auth_session


def _session_user(db: Session, settings: Settings, auth_session: AuthSession) -> User:
    """The active user of a session that has not expired."""
    if local_now(settings.clock) >= auth_session.expires_at:
        raise Unauthenticated("Token has expired", code="TOKEN_EXPIRED")
    user = db.get(User, auth_session.user_id)
    if user is None or not user.is_active:
        raise Unauthenticated(INVALID_TOKEN_MESSAGE)
    return user


def authenticate(request: Request, db: SessionDep) -> Principal:
    token = _bearer_token(request)
    if token is None:
        raise Unauthenticated("Authentication required")
    auth_session = _find_session(db, token)
    user = _session_user(db, request.app.state.settings, auth_session)
    return Principal(user=user, session=auth_session)


CurrentPrincipal = Annotated[Principal, Depends(authenticate)]


def require_roles(*roles: str) -> Callable[[Principal], Principal]:
    """Dependency factory: authenticated (401), then role allowed (403)."""

    def check(principal: CurrentPrincipal) -> Principal:
        if principal.user.role not in roles:
            raise Forbidden("Your role does not allow this action")
        return principal

    return check


# Same type as CurrentPrincipal. Routes use this name to say that any authenticated role may call them.
AnyUser = CurrentPrincipal
AdminOnly = Annotated[Principal, Depends(require_roles("admin"))]
StaffOnly = Annotated[Principal, Depends(require_roles("librarian", "admin"))]
