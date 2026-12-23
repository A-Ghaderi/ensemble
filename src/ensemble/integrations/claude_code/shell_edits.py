"""Shell commands that edit files, recorded by the session that ran them (stdlib only).

A file a shell command writes (``sed -i``, ``cat > f <<EOF``, a Python one-liner) used to be noticed
only by the daemon's file watcher, as the person's own edit, after the agent's session had moved on.
Agents that do all their editing through the shell (Codex) then never had an edit of their own.

So the check before a shell command keeps a copy of each file it will write, here, under the tool
call's id; after the command, the session compares and records what changed, as an edit tool's
change would be. The copies live in a private temp folder and are deleted once read (or after a day).
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Mapping
from typing import Any, Final

STALE_AFTER: Final = 24 * 3600.0
"""Copies of a command whose result never came back (the agent was stopped) are dropped after this."""
MAX_FILES: Final = 8
_ID: Final = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


def folder() -> str:
    """Private to this user (the hook path stays light: no ``tempfile`` or ``pathlib``)."""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    tmp = os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP") or "/tmp"  # noqa: S108
    return os.path.join(tmp, f"ensemble-{uid}", "shell")


def _path(tool_use_id: object) -> str | None:
    if not isinstance(tool_use_id, str) or not _ID.fullmatch(tool_use_id):
        return None
    return os.path.join(folder(), f"{tool_use_id.replace(':', '_')}.json")


def keep(tool_use_id: object, root: str, files: Mapping[str, str | None]) -> bool:
    """Keep *files* (repo-relative path -> content now, ``None`` if unreadable) until the command ends."""
    path = _path(tool_use_id)
    if path is None or not files:
        return False
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        _drop_stale(os.path.dirname(path))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"root": root, "files": dict(list(files.items())[:MAX_FILES])}, f)
    except OSError:
        return False
    return True


def waiting(tool_use_id: object) -> bool:
    """Whether the check before this tool call kept files (cheap: one ``stat``)."""
    path = _path(tool_use_id)
    return path is not None and os.path.exists(path)


def take(tool_use_id: object) -> dict[str, Any] | None:
    """The kept files of this tool call (``{"root": …, "files": {path: before}}``), removed as read."""
    path = _path(tool_use_id)
    if path is None:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        os.unlink(path)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        return None
    return data


def _drop_stale(where: str) -> None:
    cutoff = time.time() - STALE_AFTER
    for name in os.listdir(where):
        old = os.path.join(where, name)
        try:
            if name.endswith(".json") and os.stat(old).st_mtime < cutoff:
                os.unlink(old)
        except OSError:
            pass


def as_edits(before: str, after: str) -> dict[str, Any]:
    """The change from *before* to *after* as a ``MultiEdit`` tool input: one replacement per changed
    region, with whole lines, so the usual edit analysis finds the definitions it touched."""
    import difflib  # noqa: PLC0415 (not on the quick hook path)

    old_lines = before.splitlines(keepends=True)
    new_lines = after.splitlines(keepends=True)
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    found = [
        {"old_string": "".join(old_lines[i1:i2]), "new_string": "".join(new_lines[j1:j2])}
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    ]
    return {"edits": found}
