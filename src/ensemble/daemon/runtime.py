"""Where a checkout's daemon lives: its identity, socket, lock and log (stdlib only).

One daemon serves one checkout (repo root) of one project. Its files live in a private runtime
directory (mode 0700, owned by the user), so only the user's own processes can talk to it. Unix
socket paths are limited to ~104 bytes, which rules out deep temp directories: we use
``$ENSEMBLE_RUNTIME_DIR``, then ``$XDG_RUNTIME_DIR/ensemble``, then ``<tmp>/ensemble-<uid>``, then
``/tmp/ensemble-<uid>``, taking the first whose socket paths fit.
"""

from __future__ import annotations

import hashlib
import os
import socket
import stat
import sys
from typing import Final, NamedTuple

from ..client.config import Config, config_home

SUPPORTED: Final = sys.platform != "win32"
"""The daemon needs Unix sockets and ``fcntl`` locks; on Windows hooks talk to the server directly."""
MAX_SOCKET_PATH: Final = 100


def checkout_key(root: str) -> str:
    """Stable id of a checkout on this machine (also the workspace key reported to the server)."""
    digest = hashlib.sha256(f"{socket.gethostname()}|{os.path.realpath(root)}".encode()).hexdigest()
    return digest[:16]


def _candidates() -> list[str]:
    uid = os.getuid() if hasattr(os, "getuid") else 0
    dirs = [os.environ.get("ENSEMBLE_RUNTIME_DIR", "")]
    if os.environ.get("XDG_RUNTIME_DIR"):
        dirs.append(os.path.join(os.environ["XDG_RUNTIME_DIR"], "ensemble"))
    tmp = os.environ.get("TMPDIR") or os.environ.get("TMP") or "/tmp"  # noqa: S108 (not `tempfile`: slow import)
    dirs += [os.path.join(tmp, f"ensemble-{uid}"), f"/tmp/ensemble-{uid}"]  # noqa: S108
    return [d for d in dirs if d]


def runtime_dir() -> str:
    """The private directory for sockets and locks (created on first use)."""
    longest_name = "0123456789abcdef.sock"
    for directory in _candidates():
        if len(os.path.join(directory, longest_name)) <= MAX_SOCKET_PATH:
            return directory
    return _candidates()[-1]


def ensure_private_dir(directory: str) -> None:
    """Create *directory* with mode 0700, refusing one that another user owns or others can write."""
    os.makedirs(directory, mode=0o700, exist_ok=True)
    info = os.stat(directory)
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        raise PermissionError(f"{directory} is owned by another user")
    if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        os.chmod(directory, 0o700)


class Runtime(NamedTuple):
    """Files of the daemon for one checkout (a ``NamedTuple``: ``dataclasses`` is slow to import)."""

    root: str
    key: str

    @classmethod
    def for_root(cls, root: str) -> Runtime:
        return cls(root=os.path.realpath(root), key=checkout_key(root))

    @classmethod
    def for_config(cls, cfg: Config) -> Runtime | None:
        return cls.for_root(cfg.root) if cfg.root else None

    @property
    def directory(self) -> str:
        return runtime_dir()

    @property
    def socket_path(self) -> str:
        return os.path.join(self.directory, f"{self.key}.sock")

    @property
    def lock_path(self) -> str:
        return os.path.join(self.directory, f"{self.key}.lock")

    @property
    def log_path(self) -> str:
        return os.path.join(config_home(), "logs", f"daemon-{self.key}.log")
