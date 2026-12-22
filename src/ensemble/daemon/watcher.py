"""Notice edits made outside hooked agents: an editor, another agent's stack, a script (stdlib only).

Polling ``git status`` instead of OS file events keeps us dependency-free, portable, and aligned
with what matters: only files git considers changed (``.gitignore`` respected) are tracked. Each scan
stats those files; a file whose ``(mtime, size)`` differs from the previous scan *changed*. A change
is reported once the file has been quiet for :data:`DEBOUNCE` seconds (an editor saving repeatedly is
one edit), unless a hooked session announced it (``expect`` before, ``edited`` after its own edit), in
which case the session reports it itself and the watcher stays silent.

The first scan only takes a baseline: work that predates the daemon is covered by the workspace
report, not replayed as fresh edits.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Final

from ..codeintel import extract_imports, interface_changes, line_delta, signatures, symbols_of_rewrite
from ..paths import really_inside
from .gitstate import Git, GitError

DEBOUNCE: Final = 2.0
EXPECT_WINDOW: Final = 120.0
"""How long a hooked session's ``expect`` covers a path (an edit tool call never takes longer)."""
EDITED_GRACE: Final = 30.0
"""How long after a hooked ``edited`` a change is still that edit (the next scan may lag it)."""
MAX_TRACKED_BYTES: Final = 1_000_000
MAX_CACHED_FILES: Final = 500

Signature = tuple[int, int]
Clock = Callable[[], float]


@dataclass
class ExternalEdit:
    """An edit no hooked session reported: what the daemon records on its own session."""

    path: str
    symbols: list[str]
    lines_added: int
    lines_removed: int
    imports: list[str] | None
    deleted: bool = False
    signatures: list[str] = field(default_factory=list)
    """Header lines of the definitions it wrote or changed (no bodies)."""
    interface: list[dict[str, str | None]] = field(default_factory=list)
    """Public definitions whose header line it changed or that it removed."""


@dataclass
class _Pending:
    first_seen: float
    last_seen: float


@dataclass
class Marks:
    """Hooked sessions' announcements: path → time of the last ``expect`` / ``edited``."""

    expected: dict[str, float] = field(default_factory=dict)
    edited: dict[str, float] = field(default_factory=dict)

    def expect(self, path: str, now: float) -> None:
        self.expected[path] = now

    def done(self, path: str, now: float) -> None:
        self.expected.pop(path, None)
        self.edited[path] = now

    def covers(self, path: str, change_seen: float) -> bool:
        expected = self.expected.get(path)
        if expected is not None and change_seen - expected <= EXPECT_WINDOW:
            return True
        edited = self.edited.get(path)
        return edited is not None and change_seen - edited <= EDITED_GRACE

    def prune(self, now: float) -> None:
        self.expected = {p: t for p, t in self.expected.items() if now - t <= EXPECT_WINDOW}
        self.edited = {p: t for p, t in self.edited.items() if now - t <= EDITED_GRACE}


class Watcher:
    """Call :meth:`scan` periodically; it returns the edits that settled since the last call."""

    def __init__(self, git: Git, clock: Clock = time.monotonic) -> None:
        self.git = git
        self.clock = clock
        self.marks = Marks()
        self._signatures: dict[str, Signature] | None = None
        self._refs: tuple[tuple[str, int, int], ...] | None = None
        self._pending: dict[str, _Pending] = {}
        self._content: dict[str, str] = {}
        """Last content seen per path, to compute what each edit changed."""
        self.changed = False
        """Set whenever any file changed (the daemon then refreshes its workspace report)."""

    # ------------------------------------------------------------------ hooks' announcements
    def expect(self, path: str) -> None:
        self.marks.expect(path, self.clock())

    def edited(self, path: str) -> None:
        now = self.clock()
        self.marks.done(path, now)
        self._pending.pop(path, None)
        self._remember(path)

    # ------------------------------------------------------------------ scanning
    def scan(self) -> list[ExternalEdit]:
        """Stat git's changed files; return edits that have settled. Raises :class:`GitError`."""
        now = self.clock()
        refs = self.git.ref_signature()
        if self._refs is not None and refs != self._refs:  # a commit, pull or push: re-report the workspace
            self.changed = True
        self._refs = refs
        current = self._stat(self.git.status_paths())
        previous, self._signatures = self._signatures, current
        if previous is None:  # baseline
            for path in current:
                self._remember(path)
            return []
        for path in _differences(previous, current):
            self.changed = True
            entry = self._pending.get(path)
            if entry is None:
                self._pending[path] = _Pending(now, now)
            else:
                entry.last_seen = now
        settled = [p for p, e in self._pending.items() if now - e.last_seen >= DEBOUNCE]
        if settled and self.git.busy():  # mid-rebase or merge: wait until git is done moving files
            self.marks.prune(now)
            return []
        edits: list[ExternalEdit] = []
        for path in settled:
            entry = self._pending.pop(path)
            if self.marks.covers(path, entry.first_seen) or self.marks.covers(path, entry.last_seen):
                self._remember(path)
                continue
            if self._as_committed(path):  # a pull, rebase or checkout brought it: nobody edited it here
                self._remember(path)
                continue
            edits.append(self._describe(path))
        self.marks.prune(now)
        return edits

    def _stat(self, paths: Iterable[str]) -> dict[str, Signature]:
        found: dict[str, Signature] = {}
        for path in paths:
            if path.endswith("/"):
                continue
            try:
                info = os.stat(self._absolute(path))
            except OSError:
                found[path] = (-1, -1)  # deleted: still a change worth noticing
                continue
            found[path] = (info.st_mtime_ns, info.st_size)
        return found

    def _absolute(self, path: str) -> str:
        return os.path.join(self.git.root, *path.split("/"))

    def _read(self, path: str) -> str | None:
        if not really_inside(self._absolute(path), self.git.root):
            return None  # a symlink out of the repo
        try:
            if os.path.getsize(self._absolute(path)) > MAX_TRACKED_BYTES:
                return None
            with open(self._absolute(path), encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return None

    def _remember(self, path: str) -> None:
        content = self._read(path)
        if content is None:
            self._content.pop(path, None)
            return
        if len(self._content) >= MAX_CACHED_FILES and path not in self._content:
            self._content.pop(next(iter(self._content)))
        self._content[path] = content

    def _before(self, path: str) -> str:
        """Content before this edit: as last seen, else as committed (``HEAD``), else empty (new file)."""
        if path in self._content:
            return self._content[path]
        try:
            return self.git.run("show", f"HEAD:{path}").decode("utf-8", errors="replace")
        except GitError:
            return ""

    def _as_committed(self, path: str) -> bool:
        """Whether *path* now reads exactly as in ``HEAD`` and the last commit to it is someone else's: a
        pull, rebase or checkout brought the change, nobody edited it here. (A quick edit-then-commit by
        this checkout's own author still counts as an edit.)"""
        current = self._read(path)
        try:
            committed: str | None = self.git.run("show", f"HEAD:{path}").decode("utf-8", errors="replace")
        except GitError:
            committed = None
        if current is None:
            same = committed is None and not os.path.exists(self._absolute(path))
        else:
            same = committed == current
        if not same:
            return False
        try:
            author = self.git.text("log", "-1", "--format=%ae", "HEAD", "--", path).strip()
            mine = self.git.text("config", "user.email").strip()
        except GitError:
            return False
        return bool(author) and author != mine

    def _describe(self, path: str) -> ExternalEdit:
        old = self._before(path)
        new = self._read(path)
        if new is None:
            self._content.pop(path, None)
            deleted = not os.path.exists(self._absolute(path))
            gone = interface_changes(path, [old], "") if deleted and old else []
            return ExternalEdit(path, [], 0, old.count("\n") if deleted else 0, None, deleted=deleted, interface=gone)
        self._remember(path)
        added, removed = line_delta(old, new)
        symbols = symbols_of_rewrite(path, old, new)
        return ExternalEdit(
            path=path,
            symbols=symbols,
            lines_added=added,
            lines_removed=removed,
            imports=extract_imports(self.git.root, path, new),
            signatures=signatures(new, path, symbols if old else None),
            interface=interface_changes(path, [old], new) if old else [],
        )


def _differences(previous: dict[str, Signature], current: dict[str, Signature]) -> list[str]:
    """Paths whose signature changed, appeared, or disappeared from git's list (reverted/committed).

    A path leaving the list because it was committed is not an edit; one leaving because it was
    reverted is. We can't tell them apart cheaply, so only content changes of listed paths count,
    plus appearances (a clean file got edited) and deletions.
    """
    return [p for p, sig in current.items() if previous.get(p) != sig]
