"""The ASGI application: HTTP API, live event stream and the dashboard.

Run with ``ensemble serve`` (or ``uvicorn ensemble.server.app:create_app --factory``). Configuration
comes from arguments or the environment: ``ENSEMBLE_DB``, ``ENSEMBLE_ADMIN_TOKEN``,
``ENSEMBLE_CORS_ORIGINS`` (comma-separated) and, for the GitHub App, the ``ENSEMBLE_GITHUB_*``
variables described in :mod:`.github`.
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import __version__
from . import api
from .api.feed import ChangeFeed
from .api.headers import BodyLimitMiddleware, SecurityHeadersMiddleware
from .api.limits import RateLimiter, request_rate
from .api.stream import StreamTickets
from .api.versions import VersionMiddleware
from .github import GitHubApp, GitHubGateway
from .github_users import GitHubUsers
from .semantic import default_judge
from .services import Ensemble
from .storage import open_database

log = logging.getLogger("ensemble.server")
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


GITHUB_REFRESH_SECONDS = 60.0


def create_app(
    db_path: str | None = None,
    admin_token: str | None = None,
    service: Ensemble | None = None,
    *,
    github: GitHubGateway | None = None,
    github_webhook_secret: str | None = None,
) -> FastAPI:
    admin_token = admin_token or os.environ.get("ENSEMBLE_ADMIN_TOKEN")
    if not admin_token:
        admin_token = "adm_" + secrets.token_urlsafe(24)
        log.warning("ENSEMBLE_ADMIN_TOKEN not set; generated one for this process: %s", admin_token)
    if service is None and github is None:
        github = GitHubApp.from_env()
    ensemble = service or Ensemble(
        open_database(db_path or os.environ.get("ENSEMBLE_DB", "ensemble.db")),
        judge=default_judge(),
        github=github,
        github_users=GitHubUsers.from_env(),
    )

    app = FastAPI(
        title="Ensemble",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=_lifespan,
    )
    app.state.ensemble = ensemble
    app.state.owns_database = service is None  # opened here, so closed here (an embedded Postgres stops)
    app.state.admin_token = admin_token
    app.state.github_webhook_secret = github_webhook_secret or os.environ.get("ENSEMBLE_GITHUB_WEBHOOK_SECRET", "")
    app.state.feed = feed = ChangeFeed()
    app.state.stream_tickets = StreamTickets()
    app.state.limits = RateLimiter()
    app.state.request_rate = request_rate()
    ensemble.db.on_commit(feed.publish)

    origins = [o.strip() for o in os.environ.get("ENSEMBLE_CORS_ORIGINS", "").split(",") if o.strip()]
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])

    app.add_middleware(VersionMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(BodyLimitMiddleware)
    api.install(app)
    _mount_dashboard(app)
    return app


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Background work for the server's lifetime: re-reviewing open pull requests as the team's work moves."""
    ensemble: Ensemble = app.state.ensemble
    stop = threading.Event()
    if ensemble.github.enabled:
        interval = float(os.environ.get("ENSEMBLE_GITHUB_REFRESH_SECONDS", GITHUB_REFRESH_SECONDS))
        threading.Thread(target=_refresh_pulls, args=(ensemble, stop, interval), name="github", daemon=True).start()
    try:
        yield
    finally:
        stop.set()
        if app.state.owns_database:
            # explicitly: uvicorn re-raises SIGTERM after shutdown, so exit handlers may never run
            ensemble.db.close()


def _refresh_pulls(ensemble: Ensemble, stop: threading.Event, interval: float) -> None:
    while not stop.wait(interval):
        try:
            ensemble.github.refresh()
        except Exception:  # a bad sweep must not end the loop
            log.exception("re-reviewing pull requests failed")


def _mount_dashboard(app: FastAPI) -> None:
    if not WEB_DIR.is_dir():
        return
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> Response:
        page = WEB_DIR / "index.html"
        if page.exists():
            return FileResponse(page)
        return JSONResponse({"ok": True, "message": "Ensemble server. Dashboard not built."})
