"""Where a CLI command runs: the project root, its configuration and credentials, and the API client.

Also home to :class:`CliError`, the one exception commands raise for problems the user must fix.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, TypeVar

from ..client import ApiError, Client, Config, cred_key, git, load_config, load_credentials, save_credentials
from ..client.approvals import AGENT_MARKERS
from ..integrations.claude_code.sessions import SessionCache
from ..paths import REPO_CONFIG_DIR, REPO_CONFIG_FILE, find_repo_root, repo_relative, to_repo_pattern

DEFAULT_PREFS: dict[str, Any] = {"share_prompts": "task"}
SESSION_VARS: Final = ("CODEX_SESSION_ID", "CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID")
"""What agents set in the shells they run commands in: the session id their hooks get too. Codex first:
one started by Claude Code inherits Claude's."""
T = TypeVar("T")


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


def agent_session(project: Project) -> str | None:
    """The Ensemble session of the agent running this command in its shell; ``None`` for a person's terminal.

    By the session id the agent puts in its shell. One that names no session of this project (no hooks
    here, or the agent works in another repository) is no session: never guess another agent's. Agents
    that set no id (Gemini CLI, Cursor) get the latest hook-registered one of this checkout, as over MCP.
    """
    ids = [value for var in SESSION_VARS if (value := os.environ.get(var))]
    for external in ids:
        found = SessionCache(project.cfg, external).load()
        if found:
            return found
    if ids or not any(os.environ.get(marker) for marker in AGENT_MARKERS):
        return None
    try:
        return str(project.client.resolve_session(cwd=project.root)["id"])
    except ApiError as error:
        if error.status != 404:
            raise
        return None


def as_agent(project: Project, call: Callable[[str | None], T]) -> T:
    """Run ``call(session_id)`` as :func:`agent_session`; without a session if the server no longer knows it."""
    session_id = agent_session(project)
    try:
        return call(session_id)
    except ApiError as error:
        if session_id and error.status in (403, 404) and "session" in (error.detail or "").lower():
            return call(None)
        raise


def to_repo_path(raw: str, project: Project) -> str:
    """A path typed by the user (relative to the cwd, or absolute) as a repo-relative path."""
    rel = repo_relative(raw, project.root, cwd=os.getcwd())
    return rel if rel is not None else to_repo_pattern(raw, project.root)


def check_repo_config(root: str, server: str, project_id: str, *, force: bool) -> None:
    """Raise the error :func:`write_repo_config` would, without writing (check before changing the server)."""
    current = _read_object(os.path.join(root, REPO_CONFIG_DIR, REPO_CONFIG_FILE))
    wanted = {"server": server.rstrip("/"), "project_id": project_id}
    if current and {k: current.get(k) for k in wanted} != wanted and not force:
        raise CliError(
            f"this repo's .ensemble/config.json points at {current.get('server')} / {current.get('project_id')}, "
            f"not {wanted['server']} / {project_id}. If that config is your team's, use its server URL exactly; "
            "to switch this clone to another project, pass --force"
        )


def write_repo_config(root: str, server: str, project_id: str, *, force: bool, repo: str | None = None) -> str:
    """Point ``<root>/.ensemble/config.json`` at *server*/*project_id*; returns its path.

    Refuses to re-point a config at a different project unless *force* is set, and keeps any other
    keys in the file. *repo* names this repository in a multi-repo project (``""`` removes the name).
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
    data: dict[str, Any] = {**current, **wanted}
    if repo is not None:
        data.pop("repo", None)
        if repo:
            data["repo"] = repo
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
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
