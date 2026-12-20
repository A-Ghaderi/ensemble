"""``ensemble deploy``: the files to run a team server somewhere everyone can reach, plus the next steps.

Targets: ``compose`` (any host with Docker: the server behind Caddy, which gets HTTPS certificates on
its own), ``fly`` (Fly.io) and ``render`` (Render). Each writes a folder with the configuration and a
fresh admin token (mode 0600, never inside a file meant to be committed), then prints what to run.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
from importlib import resources

from ... import __version__
from ..context import CliError
from ..output import done, me, out, style
from . import Registry

TARGETS = ("compose", "fly", "render")
IMAGE = f"ghcr.io/a-ghaderi/ensemble:{__version__}"
_FILES = {
    "compose": {"docker-compose.yml": "docker-compose.yml", "Caddyfile": "Caddyfile", "env": ".env"},
    "fly": {"fly.toml": "fly.toml"},
    "render": {"render.yaml": "render.yaml"},
}
_PRIVATE = {".env"}


def register(r: Registry) -> None:
    p = r.add("deploy", deploy, "write the files to run a team server (Docker + HTTPS, Fly.io or Render)")
    p.add_argument("target", choices=TARGETS, help="compose: any host with Docker; fly: Fly.io; render: Render")
    p.add_argument("--dir", default="ensemble-server", help="folder to write (default ./ensemble-server)")
    p.add_argument("--domain", help="compose: the server's DNS name, e.g. ensemble.example.com (required)")
    p.add_argument("--name", default="ensemble", help="fly/render: the app or service name (default ensemble)")
    p.add_argument("--region", default="iad", help="fly: the primary region (default iad)")
    p.add_argument("--image", default=IMAGE, help=f"the server image (default {IMAGE})")
    p.add_argument("--force", action="store_true", help="overwrite files in an existing folder")


def render_template(text: str, values: dict[str, str]) -> str:
    """Fill ``{{name}}`` placeholders; every one must have a value."""

    def fill(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise KeyError(key)
        return values[key]

    return re.sub(r"\{\{(\w+)\}\}", fill, text)


def _write(path: str, text: str, private: bool) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    if private:
        os.chmod(path, 0o600)


def deploy(a: argparse.Namespace) -> int:
    if a.target == "compose" and not a.domain:
        raise CliError("compose needs --domain: the DNS name that points at the host (for the HTTPS certificate)")
    if a.domain and not re.fullmatch(r"[A-Za-z0-9.-]+", a.domain):
        raise CliError(f"--domain must be a host name like ensemble.example.com, not {a.domain!r}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", a.name):
        raise CliError("--name must be lowercase letters, digits and dashes")
    files = _FILES[a.target]
    targets = [os.path.join(a.dir, name) for name in [*files.values(), "admin_token"]]
    existing = [t for t in targets if os.path.exists(t)]
    if existing and not a.force:
        raise CliError(f"{existing[0]} exists; pass --force to overwrite, or choose another --dir")
    os.makedirs(a.dir, exist_ok=True)
    token = "adm_" + secrets.token_urlsafe(24)
    values = {"image": a.image, "domain": a.domain or "", "name": a.name, "region": a.region, "admin_token": token}
    source = resources.files("ensemble") / "deploy_templates" / a.target
    for template, name in files.items():
        _write(
            os.path.join(a.dir, name),
            render_template((source / template).read_text("utf-8"), values),
            private=name in _PRIVATE,
        )
    _write(os.path.join(a.dir, "admin_token"), token + "\n", private=True)
    done(f"Wrote {', '.join(files.values())} and admin_token to {a.dir}/ (keep admin_token and .env private)")
    out()
    token_arg = f'"$(cat {os.path.join(a.dir, "admin_token")})"'
    if a.target == "compose":
        url = f"https://{a.domain}"
        steps = [
            f"Point the DNS name {a.domain} at a host with Docker, with ports 80 and 443 open.",
            f"Copy {a.dir}/ to that host and run there:  docker compose up -d",
            "Caddy gets the HTTPS certificate on first start (allow a minute).",
        ]
    elif a.target == "fly":
        url = f"https://{a.name}.fly.dev"
        steps = [
            f"cd {a.dir}",
            f"fly launch --copy-config --no-deploy --name {a.name}",
            "fly volumes create ensemble_data --size 1",
            'fly secrets set ENSEMBLE_ADMIN_TOKEN="$(cat admin_token)"',
            "fly deploy",
        ]
    else:
        url = f"https://{a.name}.onrender.com"
        steps = [
            f"Commit {a.dir}/render.yaml (not admin_token) to a Git repository Render can read.",
            "In Render: New → Blueprint → that repository. Render makes its own admin token:",
            f"copy ENSEMBLE_ADMIN_TOKEN from the service's Environment tab into {a.dir}/admin_token.",
        ]
    out(style.bold("Next:"))
    for i, step in enumerate(steps, 1):
        out(f"  {i}. {step}")
    out(f"  {len(steps) + 1}. Check it:  curl {url}/api/v1/health")
    out(f"  {len(steps) + 2}. In your repo:  {style.cyan(f'{me()} up --server {url} --admin-token {token_arg}')}")
    out(style.dim("     then commit the files it names, and send teammates the join line it prints."))
    return 0
