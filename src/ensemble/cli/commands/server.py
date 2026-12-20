"""``ensemble serve``: run the coordination server (the only command needing the ``server`` extra)."""

from __future__ import annotations

import argparse
import os
import secrets

from ... import __version__
from ..context import CliError
from ..output import out, style
from . import Registry

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
DEFAULT_DB = "ensemble.db"


def register(r: Registry) -> None:
    p = r.add("serve", serve, "run the Ensemble server")
    p.add_argument("--host", default=DEFAULT_HOST)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--db", help=f"SQLite path (default $ENSEMBLE_DB or ./{DEFAULT_DB})")
    p.add_argument("--admin-token", help="admin token (default $ENSEMBLE_ADMIN_TOKEN, else generated)")
    p.add_argument("--log-level", default="info")


def serve(a: argparse.Namespace) -> int:
    try:
        import uvicorn  # noqa: PLC0415 (lazy: the CLI stays stdlib-only without the server extra)

        from ...server.app import create_app  # noqa: PLC0415 (lazy: see above)
    except ImportError:
        raise CliError("server dependencies missing: pip install 'ensemble-agents[server]'") from None
    token = a.admin_token or os.environ.get("ENSEMBLE_ADMIN_TOKEN")
    if not token:
        token = "adm_" + secrets.token_urlsafe(24)
        out(style.bold("Generated admin token (set ENSEMBLE_ADMIN_TOKEN to keep it stable):"))
        out(f"  {style.yellow(token)}")
    db = a.db or os.environ.get("ENSEMBLE_DB", DEFAULT_DB)
    url = f"http://{a.host}:{a.port}"
    out(f"Ensemble {__version__} on {style.cyan(url)}  (db: {db})")
    out(style.dim(f"Create a project:  ensemble init --server {url} --admin-token <token> --name <project> --as <you>"))
    uvicorn.run(create_app(db_path=db, admin_token=token), host=a.host, port=a.port, log_level=a.log_level)
    return 0
