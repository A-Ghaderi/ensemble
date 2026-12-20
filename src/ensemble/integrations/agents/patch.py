"""Codex's ``apply_patch`` format, read as one edit per file (stdlib only: it runs in hooks).

::

    *** Begin Patch
    *** Update File: src/app.py
    @@ def main():
     context
    -old line
    +new line
    *** Add File: src/new.py
    +content
    *** Delete File: src/gone.py
    *** End Patch
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

BEGIN = "*** Begin Patch"
END = "*** End Patch"
_FILE_HEADERS = {"*** Add File: ": "add", "*** Update File: ": "update", "*** Delete File: ": "delete"}


@dataclass
class FilePatch:
    action: Literal["add", "update", "delete"]
    path: str
    move_to: str | None = None
    added: list[str] = field(default_factory=list)
    """``add``: the new file's lines."""
    hunks: list[tuple[str, str]] = field(default_factory=list)
    """``update``: (old text, new text) per hunk, context lines included."""


def patch_text(tool_input: Mapping[str, Any]) -> str | None:
    """The patch an ``apply_patch`` call carries, wherever this Codex version puts it."""
    for key in ("command", "patch", "input"):
        value = tool_input.get(key)
        if isinstance(value, list):
            value = next((v for v in reversed(value) if isinstance(v, str) and BEGIN in v), None)
        if isinstance(value, str) and BEGIN in value:
            return value
    return None


def parse(text: str) -> list[FilePatch]:
    """Every file the patch touches (unknown lines are skipped: a hook never fails on a patch)."""
    files: list[FilePatch] = []
    old: list[str] = []
    new: list[str] = []

    def close_hunk() -> None:
        if files and files[-1].action == "update" and (old or new):
            files[-1].hunks.append(("\n".join(old), "\n".join(new)))
        old.clear()
        new.clear()

    for line in text.splitlines():
        header = next((h for h in _FILE_HEADERS if line.startswith(h)), None)
        if header is not None:
            close_hunk()
            action = _FILE_HEADERS[header]
            files.append(FilePatch(action, line[len(header) :].strip()))  # type: ignore[arg-type]
        elif not files or line in (BEGIN, END) or line.startswith("*** End of File"):
            continue
        elif line.startswith("*** Move to: "):
            files[-1].move_to = line[len("*** Move to: ") :].strip()
        elif files[-1].action == "add":
            if line.startswith("+"):
                files[-1].added.append(line[1:])
        elif files[-1].action == "update":
            if line.startswith("@@"):
                close_hunk()
            elif line.startswith("-"):
                old.append(line[1:])
            elif line.startswith("+"):
                new.append(line[1:])
            elif line.startswith(" ") or line == "":
                old.append(line[1:])
                new.append(line[1:])
    close_hunk()
    return files


def as_tool_calls(tool_input: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """``(tool name, tool input)`` per file in Claude Code's terms: ``MultiEdit`` for an update,
    ``Write`` for a new file (and for a deleted one, emptied)."""
    text = patch_text(tool_input)
    if text is None:
        return []
    calls: list[tuple[str, dict[str, Any]]] = []
    for f in parse(text):
        if f.action == "add":
            calls.append(("Write", {"file_path": f.path, "content": "\n".join(f.added) + "\n"}))
        elif f.action == "delete":
            calls.append(("Write", {"file_path": f.path, "content": ""}))
        else:
            edits = [{"old_string": o, "new_string": n} for o, n in f.hunks]
            calls.append(("MultiEdit", {"file_path": f.move_to or f.path, "edits": edits}))
    return calls
