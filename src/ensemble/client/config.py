"""Local configuration: where the server is, which project this repo belongs to, and who I am.

Resolution order (first wins):
  1. environment: ``ENSEMBLE_SERVER``, ``ENSEMBLE_PROJECT``, ``ENSEMBLE_TOKEN``
  2. the repo file ``<root>/.ensemble/config.json`` → ``server``, ``project_id`` (committed)
  3. the user file ``~/.config/ensemble/credentials.json`` keyed by ``"<server>|<project_id>"`` →
     ``token``, ``member``, ``prefs`` (mode 0600, never committed)
"""

from __future__ import annotations

import json
import os
import re
import stat
from typing import Any, Final

from ..paths import REPO_CONFIG_DIR, REPO_CONFIG_FILE, find_repo_root


def config_home() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "ensemble")


def credentials_path() -> str:
    return os.environ.get("ENSEMBLE_CREDENTIALS") or os.path.join(config_home(), "credentials.json")


def load_credentials() -> dict[str, Any]:
    try:
        with open(credentials_path(), encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_credentials(data: dict[str, Any]) -> None:
    path = credentials_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.replace(tmp, path)
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def cred_key(server: str, project_id: str) -> str:
    return f"{server.rstrip('/')}|{project_id}"


class Config:
    """Where the server is, which project this checkout belongs to, and who I am.

    A plain class, not a dataclass: hooks import this on every tool call, and ``dataclasses`` (with
    ``inspect``) would add a few milliseconds to each.
    """

    __slots__ = ("member", "prefs", "project_id", "repo", "root", "server", "token")

    def __init__(
        self,
        server: str = "",
        project_id: str = "",
        token: str = "",
        member: str = "",
        root: str | None = None,
        prefs: dict[str, Any] | None = None,
        repo: str = "",
    ) -> None:
        self.server = server
        self.project_id = project_id
        self.token = token
        self.member = member
        self.root = root
        self.prefs: dict[str, Any] = prefs if prefs is not None else {}
        self.repo = repo
        """This repository's name in a project of several repositories: its paths go to the server as
        ``<repo>/<path>``. Empty for a project's only (or first) repository."""

    def __repr__(self) -> str:
        fields = ", ".join(
            f"{name}={getattr(self, name)!r}" for name in ("server", "project_id", "member", "root", "repo")
        )
        return f"Config({fields})"  # never the token

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Config):
            return NotImplemented
        return all(getattr(self, name) == getattr(other, name) for name in self.__slots__)

    __hash__ = None  # type: ignore[assignment]  # mutable, like the dataclass it replaces

    @property
    def complete(self) -> bool:
        return bool(self.server and self.project_id and self.token)

    def pref(self, key: str, default: Any = None) -> Any:
        return self.prefs.get(key, default)


REPO_NAME: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
"""A repository's name within a project (a path segment, so no slashes)."""


def load_config(cwd: str | None = None) -> Config:
    cwd = cwd or os.getcwd()
    cfg = Config()
    root = find_repo_root(cwd)
    cfg.root = root
    if root:
        try:
            with open(os.path.join(root, REPO_CONFIG_DIR, REPO_CONFIG_FILE), encoding="utf-8") as f:
                repo = json.load(f)
            cfg.server = repo.get("server", "") or ""
            cfg.project_id = repo.get("project_id", "") or ""
            name = repo.get("repo", "") or ""
            cfg.repo = name if isinstance(name, str) and REPO_NAME.match(name) else ""
        except (OSError, ValueError):
            pass
    cfg.server = (os.environ.get("ENSEMBLE_SERVER") or cfg.server).rstrip("/")
    cfg.project_id = os.environ.get("ENSEMBLE_PROJECT") or cfg.project_id
    if cfg.server and cfg.project_id:
        entry = load_credentials().get(cred_key(cfg.server, cfg.project_id), {})
        cfg.token = entry.get("token", "")
        cfg.member = entry.get("member", "")
        cfg.prefs = entry.get("prefs", {}) or {}
    cfg.token = os.environ.get("ENSEMBLE_TOKEN") or cfg.token
    return cfg
