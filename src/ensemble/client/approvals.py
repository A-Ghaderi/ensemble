"""A person's approval of their agents' changes to shared interfaces.

A *shared interface change* is a public function or class, used by another file before the change,
whose header line changed or that was removed (:func:`ensemble.codeintel.interface_changes`): git
merges such a change silently with teammates' new calls to the old shape. When the team turns
approval on (``"approve_interfaces": true`` under ``"land"`` in ``.ensemble/team.json``),
``ensemble land`` pushes such a change only after a person has approved it, in VS Code's Ensemble panel
or with ``ensemble approve``.

An approval names the exact change (file, symbol, old header, new header), so changing the interface
again needs a new one. Approvals stay on this machine, in the git directory.

This is a guardrail against an agent going ahead without its person, not a boundary against a hostile
program running as you: ``ensemble approve`` refuses to run from an agent's shell (so text a teammate
planted can't talk an agent into approving), but anything with your shell can write your files.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final

from ..codeintel import interface_changes

APPROVALS_FILE: Final = "ensemble-approvals.json"
"""In the git dir: ``{change id: {"at": unix time, "path", "symbol"}}``."""
SETTING: Final = "approve_interfaces"
MAX_FILES: Final = 300
"""At most this many changed files are read for interface changes."""
MAX_USERS: Final = 5
GIT_TIMEOUT: Final = 30.0
AGENT_MARKERS: Final = (
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "AI_AGENT",
    "CODEX_SANDBOX",
    "CODEX_SANDBOX_NETWORK_DISABLED",
    "GEMINI_CLI",
    "CURSOR_AGENT",
    "ENSEMBLE_AGENT",
)
"""Environment variables coding agents set in the shells they run commands in."""


@dataclass(frozen=True)
class InterfaceChange:
    id: str
    path: str
    symbol: str
    kind: str
    before: str
    after: str | None
    used_in: list[str] = field(default_factory=list)
    approved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def change_id(path: str, symbol: str, before: str, after: str | None) -> str:
    raw = "\0".join((path, symbol, before, after if after is not None else "\0removed"))
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def run_by_agent(env: Mapping[str, str] | None = None) -> str | None:
    """The marker showing that this process runs in a coding agent's shell, if any."""
    env = os.environ if env is None else env
    return next((name for name in AGENT_MARKERS if env.get(name)), None)


def _git(root: str, *args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def git_dir(root: str) -> str | None:
    out = _git(root, "rev-parse", "--absolute-git-dir")
    return out.strip() or None if out else None


def default_base(root: str, remote: str = "origin") -> str | None:
    """Where this branch's work starts: the merge-base with its upstream (else the remote's default branch)."""
    for ref in ("@{upstream}", f"{remote}/HEAD", f"{remote}/main", f"{remote}/master"):
        base = _git(root, "merge-base", "HEAD", ref)
        if base and base.strip():
            return base.strip()
    return None


def _users(root: str, base: str, path: str, symbol: str) -> list[str]:
    """Other files that mention *symbol* (its last part) as a word at *base*: who used the old shape."""
    name = symbol.rsplit(".", 1)[-1]
    out = _git(root, "grep", "-l", "-w", "-F", "-I", "-e", name, base, "--", ".", f":(exclude){path}")
    if not out:
        return []
    files = [line.split(":", 1)[1] if ":" in line else line for line in out.splitlines()]
    return sorted(f for f in files if f and f != path)[:MAX_USERS]


def changes(root: str, base: str, head: str | None = None) -> list[InterfaceChange]:
    """Shared interface changes between *base* and *head* (a commit; ``None``: the working tree)."""
    span = [base, head] if head else [base]
    listed = _git(root, "diff", "--name-only", "--no-renames", "-z", *span, "--")
    if not listed:
        return []
    paths = [p for p in listed.split("\0") if p][:MAX_FILES]
    approved = load(root)
    found: list[InterfaceChange] = []
    for path in paths:
        old = _git(root, "show", f"{base}:{path}")
        if not old:
            continue  # a new file: nothing used its interface before
        new = _read(root, path) if head is None else _git(root, "show", f"{head}:{path}")
        for c in interface_changes(path, [old], new or ""):
            if c["kind"] == "added":
                continue
            symbol, before = str(c["symbol"]), str(c["before"] or "")
            users = _users(root, base, path, symbol)
            if not users:
                continue
            cid = change_id(path, symbol, before, c["after"])
            found.append(InterfaceChange(cid, path, symbol, str(c["kind"]), before, c["after"], users, cid in approved))
    return found


def _read(root: str, path: str) -> str | None:
    try:
        with open(os.path.join(root, *path.split("/")), encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def _file(root: str) -> str | None:
    where = git_dir(root)
    return os.path.join(where, APPROVALS_FILE) if where else None


def load(root: str) -> dict[str, Any]:
    path = _file(root)
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def approve(root: str, items: Iterable[InterfaceChange], now: float | None = None) -> list[str]:
    """Record approval of *items*; returns their ids."""
    path = _file(root)
    if not path:
        raise OSError("not a git repository")
    data = load(root)
    when = time.time() if now is None else now
    ids = []
    for c in items:
        data[c.id] = {"at": when, "path": c.path, "symbol": c.symbol}
        ids.append(c.id)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)
    return ids


def pending(items: Sequence[InterfaceChange]) -> list[InterfaceChange]:
    return [c for c in items if not c.approved]


def agent_note(root: str, path: str, interface: Sequence[Mapping[str, Any]]) -> str | None:
    """What an agent is told right after it changes an interface other files use, when the team wants
    a person to approve such changes: so it tells its user now rather than finding out at ``land``."""
    names = [str(c["symbol"]) for c in interface if c.get("kind") in ("changed", "removed")][:3]
    used = [n for n in names if _users(root, "HEAD", path, n)]
    if not used:
        return None
    listed = ", ".join(f"`{n}`" for n in used)
    return (
        f"[Ensemble] You changed the interface of {listed} in `{path}`, which other files use. This team wants a "
        "person to approve such changes before they land: tell your user what changed and why. They approve it "
        "in VS Code's Ensemble panel or by running `ensemble approve` in their own terminal; you can't approve "
        "it yourself, and `ensemble land` will wait for it."
    )


def describe(c: InterfaceChange) -> str:
    """One line for a person or an agent: ``path: before → after (used in a, b)``."""
    after = c.after if c.after is not None else "(removed)"
    users = ", ".join(c.used_in[:3]) + (", …" if len(c.used_in) > 3 else "")
    return f"{c.path}: {c.before} → {after} (used in {users})"
