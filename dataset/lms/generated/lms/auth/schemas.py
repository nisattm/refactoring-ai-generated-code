"""Request and response schemas of module 2 (section 6)."""

from __future__ import annotations

import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    StrictBool,
    StringConstraints,
    TypeAdapter,
    ValidationError,
)
from pydantic_core import PydanticCustomError

from lms.auth.models import User
from lms.auth.passwords import password_problem
from lms.core.schemas import RequestModel
from lms.core.text import is_valid_email
from lms.core.timeutil import format_datetime

Role = Literal["member", "librarian", "admin"]
StaffRole = Literal["librarian", "admin"]


def _check_policy(value: str) -> str:
    problem = password_problem(value)
    if problem is not None:
        raise ValueError(problem)
    return value


def _check_email(value: str) -> str:
    value = value.lower()
    if len(value) > 254:
        raise ValueError("e-mail must be at most 254 characters")
    if not is_valid_email(value):
        raise ValueError("invalid e-mail address")
    return value


# Passwords are kept exactly as sent: no trimming.
RawPassword = Annotated[str, StringConstraints(strip_whitespace=False)]
NewPassword = Annotated[RawPassword, AfterValidator(_check_policy)]
EmailAddress = Annotated[str, AfterValidator(_check_email)]
FullName = Annotated[str, Field(min_length=1, max_length=200)]


def _reject_null(inner: Any) -> BeforeValidator:
    """Reject an explicit ``null`` with the error that the non-null type ``inner`` gives for it."""
    adapter = TypeAdapter(inner)

    def check(value: Any) -> Any:
        if value is None:
            try:
                adapter.validate_python(None)
            except ValidationError as exc:
                raise PydanticCustomError("null_not_allowed", exc.errors()[0]["msg"]) from None
            raise PydanticCustomError("null_not_allowed", "null is not allowed")
        return value

    return BeforeValidator(check)


class LoginIn(RequestModel):
    # No format check on the e-mail: an unknown address is just invalid credentials (LIB-AUTH-08).
    email: Annotated[str, Field(min_length=1)]
    password: Annotated[RawPassword, Field(min_length=1)]


class ChangePasswordIn(RequestModel):
    current_password: Annotated[RawPassword, Field(min_length=1)]
    new_password: NewPassword


class ResetPasswordIn(RequestModel):
    new_password: NewPassword


class UserCreateIn(RequestModel):
    email: EmailAddress
    full_name: FullName
    role: StaffRole
    password: NewPassword


class UserPatchIn(RequestModel):
    """Any subset of the fields; ``null`` is not accepted for any of them."""

    full_name: Annotated[FullName | None, _reject_null(FullName)] = None
    role: Annotated[StaffRole | None, _reject_null(StaffRole)] = None
    is_active: Annotated[StrictBool | None, _reject_null(StrictBool)] = None


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    is_active: bool
    member_id: int | None
    created_at: str
    last_login_at: str | None


def _format_optional(value: datetime.datetime | None) -> str | None:
    return format_datetime(value) if value else None


def user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
        member_id=user.member_id,
        created_at=format_datetime(user.created_at),
        last_login_at=_format_optional(user.last_login_at),
    )


class LoginOut(BaseModel):
    access_token: str
    token_type: str
    expires_at: str
    user: UserOut
