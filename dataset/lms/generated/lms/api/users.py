"""User management endpoints (section 6.4)."""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request, Response
from sqlalchemy.orm import Session

from lms.api.common import UserId, ensure_own_user_or_admin, now_of, patch_fields, search_needle
from lms.auth import service
from lms.auth.deps import AdminOnly, CurrentPrincipal
from lms.auth.models import User
from lms.auth.schemas import ResetPasswordIn, Role, UserCreateIn, UserOut, UserPatchIn, user_out
from lms.core.db import SessionDep
from lms.core.pagination import Page, PageDep, paginate, paginate_sequence
from lms.core.text import normalize

router = APIRouter(prefix="/users", tags=["users"])


def _user_list_stmt(*, role: Role | None, is_active: bool | None) -> sa.Select[tuple[User]]:
    """Users ordered by id, filtered by the SQL-level criteria."""
    stmt = sa.select(User).order_by(User.id)
    if role is not None:
        stmt = stmt.where(User.role == role)
    if is_active is not None:
        stmt = stmt.where(User.is_active == is_active)
    return stmt


def _matches_needle(user: User, needle: str) -> bool:
    """Whether the normalized ``needle`` occurs in the e-mail or the full name."""
    return needle in user.email_key or needle in normalize(user.full_name)


def _user_page(db: Session, stmt: sa.Select[tuple[User]], page: PageDep, q: str | None) -> Page[UserOut]:
    """One page of the users selected by ``stmt``, narrowed by the text search ``q`` if given."""
    needle = search_needle(q)
    if not needle:
        return paginate(db, stmt, page, user_out)
    # Case-insensitive matching follows LIB-COM-30, which SQLite cannot do for Turkish letters.
    matches = [user_out(u) for u in db.scalars(stmt) if _matches_needle(u, needle)]
    return paginate_sequence(matches, page)


@router.post("", response_model=UserOut, status_code=201)
def create_user(body: UserCreateIn, request: Request, db: SessionDep, admin: AdminOnly) -> UserOut:
    now = now_of(request)
    # The service takes the fields positionally, so the body cannot be passed through as one object.
    user = service.create_user(db, now, admin.user, body.email, body.full_name, body.role, body.password)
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
    return _user_page(db, _user_list_stmt(role=role, is_active=is_active), page, q)


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: UserId, db: SessionDep, principal: CurrentPrincipal) -> UserOut:
    ensure_own_user_or_admin(principal, user_id)  # before the existence check (LIB-AUTH-19)
    return user_out(service.get_user_or_404(db, user_id))


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: UserId, body: UserPatchIn, request: Request, db: SessionDep, admin: AdminOnly) -> UserOut:
    now = now_of(request)
    user = service.get_user_or_404(db, user_id)
    return user_out(service.update_user(db, now, admin.user, user, patch_fields(body)))


@router.post("/{user_id}/reset-password", status_code=204)
def reset_password(
    user_id: UserId, body: ResetPasswordIn, request: Request, db: SessionDep, admin: AdminOnly
) -> Response:
    now = now_of(request)
    user = service.get_user_or_404(db, user_id)
    service.reset_password(db, now, admin.user, user, body.new_password)
    return Response(status_code=204)
