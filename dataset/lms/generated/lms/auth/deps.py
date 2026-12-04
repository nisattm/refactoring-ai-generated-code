"""Authentication and role checks as FastAPI dependencies (LIB-AUTH-12, LIB-AUTH-24)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Annotated

import sqlalchemy as sa
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from lms.auth.models import ROLE_ADMIN, STAFF_ROLES, AuthSession, User
from lms.auth.tokens import hash_token
from lms.core.clock import local_now
from lms.core.db import SessionDep
from lms.core.errors import Forbidden, Unauthenticated
from lms.core.settings import Settings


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
    """Return the live session of ``token``; unknown and revoked tokens are rejected (401)."""
    auth_session = db.scalar(sa.select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
    if auth_session is None or auth_session.revoked_at is not None:
        raise Unauthenticated("Invalid or revoked token")
    return auth_session


def _check_not_expired(auth_session: AuthSession, settings: Settings) -> None:
    if local_now(settings.clock) >= auth_session.expires_at:
        raise Unauthenticated("Token has expired", code="TOKEN_EXPIRED")


def _session_user(db: Session, auth_session: AuthSession) -> User:
    """Return the owner of the session; a missing or inactive user is rejected like a revoked token."""
    user = db.get(User, auth_session.user_id)
    if user is None or not user.is_active:
        raise Unauthenticated("Invalid or revoked token")
    return user


def authenticate(request: Request, db: SessionDep) -> Principal:
    """Resolve the bearer token to a principal (LIB-AUTH-12).

    Checks in order: token present, session known and not revoked, session not expired, user exists and is active.
    All failures are 401.
    """
    token = _bearer_token(request)
    if token is None:
        raise Unauthenticated("Authentication required")
    auth_session = _find_session(db, token)
    settings: Settings = request.app.state.settings
    _check_not_expired(auth_session, settings)
    user = _session_user(db, auth_session)
    return Principal(user=user, session=auth_session)


CurrentPrincipal = Annotated[Principal, Depends(authenticate)]


def require_roles(*roles: str) -> Callable[[Principal], Principal]:
    """Dependency factory: authenticated (401), then role allowed (403)."""

    def check(principal: CurrentPrincipal) -> Principal:
        if principal.user.role not in roles:
            raise Forbidden("Your role does not allow this action")
        return principal

    return check


# Same dependency as ``CurrentPrincipal``; endpoints use this name where any role is allowed.
AnyUser = CurrentPrincipal
AdminOnly = Annotated[Principal, Depends(require_roles(ROLE_ADMIN))]
StaffOnly = Annotated[Principal, Depends(require_roles(*STAFF_ROLES))]
