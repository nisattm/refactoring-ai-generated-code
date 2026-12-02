"""Login-related errors of the auth package (LIB-AUTH-08 to LIB-AUTH-11)."""

from __future__ import annotations

from lms.core.errors import ApiError, Forbidden

INVALID_CREDENTIALS_MESSAGE = "Invalid e-mail or password"


class InvalidCredentials(ApiError):
    status_code = 401
    code = "INVALID_CREDENTIALS"


class AccountLocked(Forbidden):
    code = "ACCOUNT_LOCKED"


class AccountDisabled(Forbidden):
    code = "ACCOUNT_DISABLED"


def invalid_credentials() -> ApiError:
    return InvalidCredentials(INVALID_CREDENTIALS_MESSAGE)
