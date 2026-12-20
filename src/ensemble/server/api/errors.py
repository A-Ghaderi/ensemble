"""The one place where domain errors become HTTP responses."""

from __future__ import annotations

from typing import Final

from fastapi import FastAPI, Request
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


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(EnsembleError, _handle)
