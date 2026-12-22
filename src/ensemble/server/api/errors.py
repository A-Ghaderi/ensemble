"""The one place where domain errors become HTTP responses."""

from __future__ import annotations

from typing import Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ..errors import (
    Conflict,
    EnsembleError,
    InvalidInput,
    NotFound,
    PermissionDenied,
    RateLimited,
    Unauthorized,
    Unavailable,
)

STATUS_CODES: Final[dict[type[EnsembleError], int]] = {
    InvalidInput: 422,
    Unauthorized: 401,
    PermissionDenied: 403,
    NotFound: 404,
    Conflict: 409,
    RateLimited: 429,
    Unavailable: 503,
}


def status_code_for(error: EnsembleError) -> int:
    for kind in type(error).__mro__:
        if kind in STATUS_CODES:
            return STATUS_CODES[kind]
    return 400


async def _handle(_: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, EnsembleError):  # registered for EnsembleError only
        raise error
    headers = {"Retry-After": str(max(1, round(error.retry_after)))} if isinstance(error, RateLimited) else None
    return JSONResponse({"detail": error.detail}, status_code=status_code_for(error), headers=headers)


MAX_VALIDATION_ERRORS: Final = 20


def _printable(text: object) -> str:
    """*text* as it can go into a JSON answer: no lone surrogates (they can't be encoded), not too long."""
    return str(text).encode("utf-8", "replace").decode("utf-8")[:300]


async def _invalid(_: Request, error: Exception) -> JSONResponse:
    """What was wrong with a request, without echoing the request: FastAPI's default quotes every
    invalid value back, which sends a 100 KB string straight back and fails outright on one with a lone
    surrogate (valid JSON, but not encodable as UTF-8)."""
    if not isinstance(error, RequestValidationError):  # registered for RequestValidationError only
        raise error
    details = [
        {
            "loc": [_printable(part) for part in e.get("loc", ())],
            "msg": _printable(e.get("msg", "")),
            "type": e.get("type"),
        }
        for e in error.errors()[:MAX_VALIDATION_ERRORS]
    ]
    return JSONResponse({"detail": details}, status_code=422)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(EnsembleError, _handle)
    app.add_exception_handler(RequestValidationError, _invalid)
