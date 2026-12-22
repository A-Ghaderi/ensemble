"""A local record of what Ensemble did in this checkout, for ``ensemble report``.

One JSON line per thing worth counting: what the hooks and MCP tools put in an agent's context (how
many characters, never the text), the warnings and blocks shown before an edit, the edits made, and
each ``ensemble land`` and how it ended. It lives in the repository's git directory (shared by its
worktrees), is never sent anywhere, and holds what teammates already see anyway: paths and names.

Writing must never get in an agent's way: every error is swallowed, and the file is cut to its newer
half when it outgrows :data:`MAX_BYTES`. Stdlib only, like the hooks that write it.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator, Mapping
from typing import Any, Final

FILE: Final = "ensemble-ledger.jsonl"
MAX_BYTES: Final = 4_000_000
"""About a month of a busy checkout; past this the older half is dropped."""


def git_common_dir(root: str) -> str | None:
    """The git directory shared by every worktree of the repository at *root*, without running git."""
    dot = os.path.join(root, ".git")
    if os.path.isdir(dot):
        return dot
    try:
        with open(dot, encoding="utf-8") as f:
            line = f.readline().strip()
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    where = os.path.normpath(os.path.join(root, line.removeprefix("gitdir:").strip()))
    try:  # a linked worktree: its git dir names the shared one
        with open(os.path.join(where, "commondir"), encoding="utf-8") as f:
            return os.path.normpath(os.path.join(where, f.read().strip()))
    except OSError:
        return where


def path(root: str) -> str | None:
    where = git_common_dir(root)
    return os.path.join(where, FILE) if where else None


def record(root: str | None, entry: Mapping[str, Any], now: float | None = None) -> None:
    """Append *entry* (with the time) to the ledger of the repository at *root*; never raises."""
    try:
        target = path(root) if root else None
        if not target:
            return
        line = json.dumps({"at": round(time.time() if now is None else now, 3), **entry}, separators=(",", ":"))
        with open(target, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            size = f.tell()
        if size > MAX_BYTES:
            _halve(target)
    except (OSError, TypeError, ValueError):
        return


def _halve(target: str) -> None:
    with open(target, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    tmp = f"{target}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(lines[len(lines) // 2 :])
    os.replace(tmp, target)


def read(root: str, since: float = 0.0) -> Iterator[dict[str, Any]]:
    """Every entry at or after *since*, oldest first; damaged lines are skipped."""
    target = path(root)
    if not target:
        return
    try:
        with open(target, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get("at"), (int, float)) and entry["at"] >= since:
                    yield entry
    except OSError:
        return


def output_chars(output: Mapping[str, Any] | None) -> int:
    """How many characters a hook's answer puts in the agent's context."""
    if not output:
        return 0
    specific = output.get("hookSpecificOutput") or {}
    parts = (
        specific.get("additionalContext"),
        specific.get("permissionDecisionReason"),
        output.get("reason"),
        output.get("systemMessage"),
    )
    return sum(len(p) for p in parts if isinstance(p, str))
