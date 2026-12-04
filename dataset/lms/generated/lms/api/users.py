"""User management endpoints (section 6.4)."""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request, Response

from lms.api.common import PositiveId, apply_filters, changed_fields, no_content, now_of, search_needle, search_page
from lms.auth import service
from lms.auth.deps import AdminOnly, CurrentPrincipal
from lms.auth.models import User
from lms.auth.schemas import ResetPasswordIn, Role, UserCreateIn, UserOut, UserPatchIn, user_out
from lms.core.db import SessionDep
from lms.core.errors import Forbidden
from lms.core.pagination import Page, PageDep
from lms.core.text import normalize

router = APIRouter(prefix="/users", tags=["users"])

UserId = PositiveId


def _user_list_stmt(role: str | None, is_active: bool | None) -> sa.Select[tuple[User]]:
    stmt = sa.select(User).order_by(User.id)
    return apply_filters(stmt, (User.role, role), (User.is_active, is_active))


def _user_matches(user: User, needle: str) -> bool:
    return needle in user.email_key or needle in normalize(user.full_name)


@router.post("", response_model=UserOut, status_code=201)
def create_user(body: UserCreateIn, request: Request, db: SessionDep, admin: AdminOnly) -> UserOut:
    user = service.create_user(db, now_of(request), admin.user, body.email, body.full_name, body.role, body.password)
    return user_out(user)


@router.get("", response_model=Page[UserOut])
def list_users(
    db: SessionDep,
    admin: AdminOnly,
    page: PageDep,
    role: Annotated[Role | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
) -> Page[UserOut]:
    stmt = _user_list_stmt(role, is_active)
    return search_page(db, stmt, page, search_needle(q), _user_matches, user_out)


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: UserId, db: SessionDep, principal: CurrentPrincipal) -> UserOut:
    # For non-admins the ownership check comes before the existence check (LIB-AUTH-19).
    if principal.user.role != "admin" and user_id != principal.user.id:
        raise Forbidden("Only your own user record can be read")
    return user_out(service.get_user_or_404(db, user_id))


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: UserId, body: UserPatchIn, request: Request, db: SessionDep, admin: AdminOnly) -> UserOut:
    now = now_of(request)
    user = service.get_user_or_404(db, user_id)
    return user_out(service.update_user(db, now, admin.user, user, changed_fields(body)))


@router.post("/{user_id}/reset-password", status_code=204)
def reset_password(user_id: UserId, body: ResetPasswordIn, request: Request, db: SessionDep, admin: AdminOnly) -> Response:
    now = now_of(request)
    user = service.get_user_or_404(db, user_id)
    service.reset_password(db, now, admin.user, user, body.new_password)
    return no_content()
