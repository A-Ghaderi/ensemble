"""Where a CLI command runs: the project root, its configuration and credentials, and the API client.

Also home to :class:`CliError`, the one exception commands raise for problems the user must fix.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

from ..client import Client, Config, cred_key, git, load_config, load_credentials, save_credentials
from ..paths import REPO_CONFIG_DIR, REPO_CONFIG_FILE, find_repo_root, repo_relative, to_repo_pattern

DEFAULT_PREFS: dict[str, Any] = {"share_prompts": True}


class CliError(Exception):
    """A user-facing error: printed as one line, exit code 2."""


@dataclass(frozen=True)
class Project:
    """A configured project with credentials, ready to call the server."""

    cfg: Config
    client: Client

    @property
    def root(self) -> str:
        return self.cfg.root or project_root()


def project_root(cwd: str | None = None) -> str:
    """Where ``.ensemble/`` and ``.claude/`` live: configured root, else git root, else cwd."""
    cwd = os.path.abspath(cwd or os.getcwd())
    configured = find_repo_root(cwd)
    if configured and os.path.isfile(os.path.join(configured, REPO_CONFIG_DIR, REPO_CONFIG_FILE)):
        return configured
    return git.toplevel(cwd) or configured or cwd


def require_project() -> Project:
    """The project configured for the current directory; :class:`CliError` if it is not usable."""
    cfg = load_config(os.getcwd())
    if not (cfg.server and cfg.project_id):
        raise CliError("no Ensemble project configured here; run `ensemble join` (or `ensemble init`) first")
    if not cfg.token:
        raise CliError(f"no credentials for {cred_key(cfg.server, cfg.project_id)}; run `ensemble join` first")
    return Project(cfg, Client.from_config(cfg))


def to_repo_path(raw: str, project: Project) -> str:
    """A path typed by the user (relative to the cwd, or absolute) as a repo-relative path."""
    rel = repo_relative(raw, project.root, cwd=os.getcwd())
    return rel if rel is not None else to_repo_pattern(raw, project.root)


def write_repo_config(root: str, server: str, project_id: str, *, force: bool) -> str:
    """Point ``<root>/.ensemble/config.json`` at *server*/*project_id*; returns its path.

    Refuses to re-point a config at a different project unless *force* is set, and keeps any other
    keys in the file.
    """
    path = os.path.join(root, REPO_CONFIG_DIR, REPO_CONFIG_FILE)
    current = _read_object(path)
    wanted = {"server": server.rstrip("/"), "project_id": project_id}
    if current and {k: current.get(k) for k in wanted} != wanted and not force:
        raise CliError(
            f"{path} already points at {current.get('server')} / {current.get('project_id')}; pass --force to overwrite"
        )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({**current, **wanted}, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return path


def _read_object(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except ValueError as e:
        raise CliError(f"{path} is not valid JSON ({e}); fix it and retry") from None
    if not isinstance(data, dict):
        raise CliError(f"{path} must contain a JSON object")
    return data


def store_credentials(server: str, project_id: str, token: str, member: str) -> None:
    """Save this member's token for the project, keeping existing preferences."""
    creds = load_credentials()
    key = cred_key(server, project_id)
    previous = creds.get(key)
    prefs = (previous.get("prefs") if isinstance(previous, dict) else None) or dict(DEFAULT_PREFS)
    creds[key] = {"token": token, "member": member, "prefs": prefs}
    save_credentials(creds)
