"""``ensemble serve``: run the coordination server (the only command needing the ``server`` extra)."""

from __future__ import annotations

import argparse
import os
import re
import secrets

from ... import __version__
from ..context import CliError
from ..output import out, style
from . import Registry

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
DEFAULT_DB = "ensemble.db"
STOP_SECONDS = 3
"""How long a stopping server lets requests finish. Without a limit it waits for ever: every daemon and open
dashboard holds a live connection."""


def register(r: Registry) -> None:
    p = r.add("serve", serve, "run the Ensemble server")
    p.add_argument("--host", default=DEFAULT_HOST)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument(
        "--db",
        help=f"SQLite path (default $ENSEMBLE_DB or ./{DEFAULT_DB}), postgresql://… for a Postgres server, or "
        "pgserver:FOLDER for an embedded Postgres (pip install 'ensemble-agents[postgres]')",
    )
    p.add_argument("--admin-token", help="admin token (default $ENSEMBLE_ADMIN_TOKEN, else generated)")
    p.add_argument(
        "--admin-token-file",
        metavar="PATH",
        help="read the admin token from this file (keeps it out of process lists and service files)",
    )
    p.add_argument("--log-level", default="info")


def _read_token_file(path: str | None) -> str:
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            token = f.read().strip()
    except OSError as error:
        raise CliError(f"cannot read the admin token file {path}: {error.strerror}") from None
    if not token:
        raise CliError(f"the admin token file {path} is empty")
    return token


def serve(a: argparse.Namespace) -> int:
    try:
        import uvicorn  # noqa: PLC0415 (lazy: the CLI stays stdlib-only without the server extra)

        from ...server.app import create_app  # noqa: PLC0415 (lazy: see above)
    except ImportError:
        raise CliError(
            'server dependencies missing: install "ensemble-agents[server]" the way you installed ensemble '
            "(pip, pipx or uv tool)"
        ) from None
    token = a.admin_token or _read_token_file(a.admin_token_file) or os.environ.get("ENSEMBLE_ADMIN_TOKEN")
    if not token:
        token = "adm_" + secrets.token_urlsafe(24)
        out(style.bold("Generated admin token (set ENSEMBLE_ADMIN_TOKEN to keep it stable):"))
        out(f"  {style.yellow(token)}")
    db = a.db or os.environ.get("ENSEMBLE_DB", DEFAULT_DB)
    url = f"http://{a.host}:{a.port}"
    shown = re.sub(r"(://[^:/@]+:)[^@]*@", r"\1***@", db)  # never print a database password
    out(f"Ensemble {__version__} on {style.cyan(url)}  (db: {shown})")
    out(style.dim("Create a project: in the repo, ensemble up --server <this server's URL> --admin-token <token>"))
    uvicorn.run(
        create_app(db_path=db, admin_token=token),
        host=a.host,
        port=a.port,
        log_level=a.log_level,
        timeout_graceful_shutdown=STOP_SECONDS,
    )
    return 0
