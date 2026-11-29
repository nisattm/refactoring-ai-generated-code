"""User management endpoints (section 6.4)."""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request, Response

from lms.api.common import PathId, body_fields, ensure_own_user_or_admin, now_of, patch_fields, search_needle
from lms.auth import service
from lms.auth.deps import AdminOnly, CurrentPrincipal
from lms.auth.models import User
from lms.auth.schemas import ResetPasswordIn, Role, UserCreateIn, UserOut, UserPatchIn, user_out
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate, paginate_sequence
from lms.core.text import normalize

router = APIRouter(prefix="/users", tags=["users"])


def _user_list_stmt(*, role: str | None, is_active: bool | None) -> sa.Select[tuple[User]]:
    """The SQL-side filters of the user list."""
    stmt = sa.select(User).order_by(User.id)
    if role is not None:
        stmt = stmt.where(User.role == role)
    if is_active is not None:
        stmt = stmt.where(User.is_active == is_active)
    return stmt


def _user_matches(user: User, needle: str) -> bool:
    """Case-insensitive matching follows LIB-COM-30, which SQLite cannot do for Turkish letters."""
    return needle in user.email_key or needle in normalize(user.full_name)


@router.post("", response_model=UserOut, status_code=201)
def create_user(body: UserCreateIn, request: Request, db: SessionDep, admin: AdminOnly) -> UserOut:
    now = now_of(request)
    return user_out(service.create_user(db, now, admin.user, **body_fields(body)))


@router.get("", response_model=Page[UserOut])
def list_users(
    db: SessionDep,
    admin: AdminOnly,
    page: PageDep,
    role: Annotated[Role | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
) -> Page[UserOut]:
    stmt = _user_list_stmt(role=role, is_active=is_active)
    needle = search_needle(q)
    if not needle:
        return paginate(db, stmt, page, user_out)
    matches = [user_out(u) for u in db.scalars(stmt) if _user_matches(u, needle)]
    return paginate_sequence(matches, page)


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: PathId, db: SessionDep, principal: CurrentPrincipal) -> UserOut:
    ensure_own_user_or_admin(principal, user_id)  # before the existence check (LIB-AUTH-19)
    return user_out(service.get_user_or_404(db, user_id))


@router.patch("/{user_id}", response_model=UserOut)
def update_user(
    user_id: PathId, body: UserPatchIn, request: Request, db: SessionDep, admin: AdminOnly
) -> UserOut:
    now = now_of(request)
    user = service.get_user_or_404(db, user_id)
    return user_out(service.update_user(db, now, admin.user, user, patch_fields(body)))


@router.post("/{user_id}/reset-password", status_code=204)
def reset_password(
    user_id: PathId, body: ResetPasswordIn, request: Request, db: SessionDep, admin: AdminOnly
) -> Response:
    now = now_of(request)
    user = service.get_user_or_404(db, user_id)
    service.reset_password(db, now, admin.user, user, body.new_password)
    return Response(status_code=204)
