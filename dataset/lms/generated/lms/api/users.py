"""User management endpoints (section 6.4)."""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Path, Query, Request, Response

from lms.api import _common
from lms.auth import service
from lms.auth.deps import AdminOnly, CurrentPrincipal
from lms.auth.models import User
from lms.auth.schemas import ResetPasswordIn, Role, UserCreateIn, UserOut, UserPatchIn, user_out
from lms.core.db import SessionDep
from lms.core.errors import Forbidden
from lms.core.pagination import Page, PageDep
from lms.core.text import normalize

router = APIRouter(prefix="/users", tags=["users"])

UserId = Annotated[int, Path(ge=1)]


@router.post("", response_model=UserOut, status_code=201)
def create_user(body: UserCreateIn, request: Request, db: SessionDep, admin: AdminOnly) -> UserOut:
    user = service.create_user(
        db, _common.now(request), admin.user, body.email, body.full_name, body.role, body.password
    )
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
    stmt = _common.where_equal(
        sa.select(User).order_by(User.id),
        (User.role, role),
        (User.is_active, is_active),
    )
    return _common.search_page(
        db, stmt, page, q, lambda u, needle: needle in u.email_key or needle in normalize(u.full_name), user_out
    )


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: UserId, db: SessionDep, principal: CurrentPrincipal) -> UserOut:
    # For non-admins the ownership check comes before the existence check (LIB-AUTH-19).
    if principal.user.role != "admin" and user_id != principal.user.id:
        raise Forbidden("Only your own user record can be read")
    return user_out(service.get_user_or_404(db, user_id))


@router.patch("/{user_id}", response_model=UserOut)
def update_user(
    user_id: UserId, body: UserPatchIn, request: Request, db: SessionDep, admin: AdminOnly
) -> UserOut:
    now = _common.now(request)
    user = service.get_user_or_404(db, user_id)
    return user_out(service.update_user(db, now, admin.user, user, _common.patch_fields(body)))


@router.post("/{user_id}/reset-password", status_code=204)
def reset_password(
    user_id: UserId, body: ResetPasswordIn, request: Request, db: SessionDep, admin: AdminOnly
) -> Response:
    now = _common.now(request)
    user = service.get_user_or_404(db, user_id)
    service.reset_password(db, now, admin.user, user, body.new_password)
    return Response(status_code=204)
