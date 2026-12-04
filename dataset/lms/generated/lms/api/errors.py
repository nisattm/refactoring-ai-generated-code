"""Exception handlers producing the common error body (LIB-COM-25 to LIB-COM-27, LIB-API-02)."""

from __future__ import annotations

import logging
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from lms.core.errors import ApiError

logger = logging.getLogger("lms")

_STATUS_CODES = {
    400: "VALIDATION_ERROR",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "BUSINESS_RULE_VIOLATION",
    415: "VALIDATION_ERROR",
    422: "VALIDATION_ERROR",
}

# Messages that replace the framework's own `detail` text.
_FIXED_MESSAGES = {404: "Resource not found", 405: "Method not allowed"}

_CLIENT_ERROR = 400
_UNPROCESSABLE = 422
_SERVER_ERROR = 500

_BODY = "body"
_LOCATION_PREFIXES = (_BODY, "query", "path", "header", "cookie")


def error_body(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=error_body(code, message, details), headers=headers)


def _field_name(loc: tuple[Any, ...]) -> str:
    # Rule 1: a body error located only by numbers (e.g. a JSON decode error at a character
    # position) does not name a field, so it is reported for the body as a whole.
    if loc and loc[0] == _BODY and all(isinstance(p, int) for p in loc[1:]):
        return _BODY
    # Rule 2: drop the location prefix ("body", "query", ...) and join the nested path with dots.
    parts = [str(p) for p in loc if p not in _LOCATION_PREFIXES]
    if parts:
        return ".".join(parts)
    # Rule 3: nothing is left but a prefix: name that prefix; with no location at all, name the body.
    return str(loc[0]) if loc else _BODY


def _validation_fields(exc: RequestValidationError) -> list[dict[str, str]]:
    fields: list[dict[str, str]] = []
    seen: set[str] = set()
    for err in exc.errors():
        name = _field_name(tuple(err.get("loc", ())))
        if name in seen:  # one entry per invalid field
            continue
        seen.add(name)
        fields.append({"field": name, "problem": str(err.get("msg", "invalid value"))})
    return fields


def _code_for_status(status: int) -> str:
    """The error code of a client or unexpected status that has no entry in `_STATUS_CODES`."""
    if status in _STATUS_CODES:
        return _STATUS_CODES[status]
    return "BUSINESS_RULE_VIOLATION" if status >= _CLIENT_ERROR else "INTERNAL_ERROR"


async def _handle_api_error(_: Request, exc: Exception) -> JSONResponse:
    # Registered for ApiError only, so Starlette passes nothing else.
    api_error = cast("ApiError", exc)
    return error_response(api_error.status_code, api_error.code, api_error.message, api_error.details)


async def _handle_validation_error(_: Request, exc: Exception) -> JSONResponse:
    # Registered for RequestValidationError only.
    validation_error = cast("RequestValidationError", exc)
    return error_response(
        _UNPROCESSABLE,
        "VALIDATION_ERROR",
        "Request validation failed",
        {"fields": _validation_fields(validation_error)},
    )


async def _handle_http_exception(_: Request, exc: Exception) -> JSONResponse:
    # Registered for StarletteHTTPException only.
    http_error = cast("StarletteHTTPException", exc)
    status = http_error.status_code
    if status >= _SERVER_ERROR:
        return error_response(status, "INTERNAL_ERROR", "Internal server error")
    code = _code_for_status(status)
    message = _FIXED_MESSAGES.get(status, str(http_error.detail))
    details: dict[str, Any] = {"fields": []} if code == "VALIDATION_ERROR" else {}
    headers = dict(http_error.headers) if http_error.headers else None
    return error_response(status, code, message, details, headers=headers)


async def _handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
    logger.error("Unhandled error", exc_info=exc)
    return error_response(_SERVER_ERROR, "INTERNAL_ERROR", "Internal server error")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _handle_api_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(Exception, _handle_unexpected)
