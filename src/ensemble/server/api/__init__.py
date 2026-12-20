"""HTTP layer: request schemas, dependencies, error mapping, routes and the live event stream."""

from __future__ import annotations

from fastapi import FastAPI

from . import github, routes, stream
from .errors import install_error_handlers


def install(app: FastAPI) -> None:
    install_error_handlers(app)
    app.include_router(routes.public)
    app.include_router(routes.admin)
    app.include_router(routes.project)
    app.include_router(stream.router, prefix="/api/v1/p/{pid}")
    app.include_router(github.router)


__all__ = ["install"]
