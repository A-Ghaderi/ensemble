"""A checkout's unmerged work, as git sees it (stdlib only).

The *working set* is everything this checkout would bring into the shared branch if merged now:
committed-but-unmerged commits plus staged, unstaged and untracked changes, all relative to the
merge-base with the shared branch (``origin/HEAD`` unless configured). For each changed file it holds:

* the changed lines in **base coordinates** (``[start, end)``, 1-based; ``start == end`` is an
  insertion before ``start``), parsed from ``git diff -U0 <merge-base>`` hunk headers;
* the **blob id** of the file at the merge-base: when two checkouts have the same blob, their line
  numbers are directly comparable;
* the **symbols** the change touches, on either side (coordinate-free, comparable across bases);
* the **blob id** of its current content: two sides ending with identical content merge cleanly;
* when the shared branch has moved on since the merge-base, the changed lines **mapped onto its tip**
  (``tip_ranges``, with ``tip_blob``), so a teammate who is up to date can still compare line numbers.

Only paths, line numbers, symbol names and blob ids leave the machine, never file contents.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from ..codeintel import symbols_at
from ..paths import build_output, normalize_path

GIT_TIMEOUT: Final = 15.0
MAX_FILES: Final = 2000
MAX_RANGES: Final = 200
MAX_SYMBOL_BYTES: Final = 2_000_000
BASE_CANDIDATES: Final = ("origin/HEAD", "origin/main", "origin/master", "upstream/main", "main", "master")

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DIFF_HEADER = re.compile(r"^diff --git a/(.+) b/(.+)$")


Hunk = tuple[int, int, int, int]


class GitError(Exception):
    pass


@dataclass
class FileDiff:
    """One file's change relative to the base, parsed from ``git diff -U0``."""

    path: str
    status: str = "modified"
    base_ranges: list[list[int]] = field(default_factory=list)
    new_ranges: list[tuple[int, int]] = field(default_factory=list)
    """Changed lines in the working file, 1-based inclusive (for symbol lookup)."""
    hunks: list[Hunk] = field(default_factory=list)
    """Raw hunk headers ``(old_start, old_len, new_start, new_len)`` (for :func:`map_ranges`)."""


def parse_diff(text: str) -> list[FileDiff]:
    """Parse ``git diff -U0 --no-renames`` output into per-file base/new line ranges."""
    files: list[FileDiff] = []
    current: FileDiff | None = None
    for line in text.splitlines():
        header = _DIFF_HEADER.match(line)
        if header:
            current = FileDiff(path=_unquote(header.group(2)))
            files.append(current)
            continue
        if current is None:
            continue
        if line.startswith("new file mode"):
            current.status = "added"
        elif line.startswith("deleted file mode"):
            current.status = "deleted"
        elif line.startswith("Binary files ") or line == "GIT binary patch":
            current.status = "binary" if current.status == "modified" else current.status
        elif line.startswith("@@"):
            hunk = _HUNK.match(line)
            if hunk is None:
                continue
            old_start, old_len = int(hunk.group(1)), int(hunk.group(2) if hunk.group(2) is not None else 1)
            new_start, new_len = int(hunk.group(3)), int(hunk.group(4) if hunk.group(4) is not None else 1)
            current.hunks.append((old_start, old_len, new_start, new_len))
            if len(current.base_ranges) < MAX_RANGES:
                # "-a,0" means "insert after base line a", i.e. before line a+1
                current.base_ranges.append(
                    [old_start, old_start + old_len] if old_len else [old_start + 1, old_start + 1]
                )
                current.new_ranges.append((new_start, new_start + max(new_len, 1) - 1))
    return files


def _unquote(path: str) -> str:
    """Paths with special characters come quoted by git (``core.quotePath``); we disable that, but be safe."""
    if len(path) >= 2 and path[0] == path[-1] == '"':
        return path[1:-1].encode().decode("unicode_escape").encode("latin-1").decode("utf-8", "replace")
    return path


def map_ranges(ranges: Sequence[Sequence[int]], hunks: Sequence[Hunk]) -> list[list[int]]:
    """Translate ``[start, end)`` line ranges of an old version into a newer one, given the hunks of
    ``git diff -U0 old new``. Lines the newer version changed map onto the whole changed region.
    """
    spans = []  # old [os, oe) → new [ns, ne), half-open; pure insertions/deletions are empty spans
    for old_start, old_len, new_start, new_len in hunks:
        os_ = old_start if old_len else old_start + 1
        ns = new_start if new_len else new_start + 1
        spans.append((os_, os_ + old_len, ns, ns + new_len))

    def start(line: int) -> int:
        """Where old line *line* (or the gap right before it) lands in the new version."""
        delta = 0
        for os_, oe, ns, ne in spans:
            if os_ <= line < oe:
                return ns  # changed upstream: the whole new region
            if oe <= line:  # entirely before (an insertion right before *line* counts too)
                delta += (ne - ns) - (oe - os_)
        return line + delta

    def end(stop: int) -> int:
        """Exclusive end in the new version for old lines ending before *stop*."""
        for os_, oe, _ns, ne in spans:
            if os_ <= stop - 1 < oe:
                return ne
        return start(stop - 1) + 1

    mapped = []
    for a, b in ranges:
        if a == b:  # an insertion point
            point = start(a)
            mapped.append([point, point])
        else:
            mapped.append([start(a), max(start(a), end(b))])
    return merge_intervals(mapped)


def merge_intervals(intervals: Iterable[Sequence[int]]) -> list[list[int]]:
    """Sort and merge overlapping ``[start, end)`` intervals (insertions are kept as points)."""
    out: list[list[int]] = []
    for start, end in sorted((int(a), int(b)) for a, b in intervals):
        if out and start < out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


class Git:
    """Runs git in one checkout. Every failure becomes :class:`GitError`."""

    def __init__(self, root: str, timeout: float = GIT_TIMEOUT) -> None:
        self.root = root
        self.timeout = timeout
        self._dirs: tuple[str, str] | None = None

    def run(self, *args: str, input_bytes: bytes | None = None) -> bytes:
        try:
            result = subprocess.run(
                ["git", "-c", "core.quotePath=false", *args],
                cwd=self.root,
                input=input_bytes,
                capture_output=True,
                timeout=self.timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise GitError(str(error)) from None
        if result.returncode != 0:
            raise GitError(result.stderr.decode(errors="replace").strip() or f"git {args[0]} failed")
        return result.stdout

    def text(self, *args: str, input_bytes: bytes | None = None) -> str:
        return self.run(*args, input_bytes=input_bytes).decode("utf-8", errors="replace")

    def value(self, *args: str) -> str | None:
        try:
            out = self.text(*args).strip()
        except GitError:
            return None
        return out or None

    def ref_signature(self) -> tuple[tuple[str, int, int], ...]:
        """Stat signature of HEAD and the branch and remote-tracking refs: it changes on commit, pull,
        rebase, checkout, fetch and push, none of which ``git status`` shows as a file change.

        The index is left out on purpose: ``git status`` itself rewrites it.
        """
        if self._dirs is None:
            out = self.value("rev-parse", "--absolute-git-dir", "--git-common-dir")
            lines = (out or "").splitlines()
            if len(lines) != 2:  # two paths asked for
                return ()
            common = lines[1] if os.path.isabs(lines[1]) else os.path.join(self.root, lines[1])
            self._dirs = (lines[0], common)
        git_dir, common = self._dirs
        files = [os.path.join(git_dir, "HEAD"), os.path.join(common, "packed-refs")]
        for sub in ("heads", "remotes"):
            for top, _, names in os.walk(os.path.join(common, "refs", sub)):
                files += [os.path.join(top, n) for n in names]
        found = []
        for path in sorted(files):
            try:
                st = os.stat(path)
            except OSError:
                continue
            found.append((path, st.st_mtime_ns, st.st_size))
        return tuple(found)

    def busy(self) -> bool:
        """Whether a rebase, merge, cherry-pick or revert is under way: files then change because git is
        moving the checkout, not because anyone edited them."""
        if self._dirs is None:
            self.ref_signature()
        if self._dirs is None:
            return False
        markers = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")
        return any(os.path.exists(os.path.join(self._dirs[0], m)) for m in markers)

    def status_paths(self) -> list[str]:
        """Paths git reports as changed or untracked (``git status``), respecting ``.gitignore``."""
        out = self.text("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
        paths: list[str] = []
        for entry in out.split("\0"):
            if len(entry) > 3 and not build_output(entry[3:]):
                paths.append(entry[3:])
        return paths

    def blob_ids(self, commit: str, paths: Sequence[str]) -> dict[str, str]:
        """Blob id of each path at *commit* (paths absent there are omitted)."""
        found: dict[str, str] = {}
        for chunk in _chunks(paths, 200):
            out = self.text("ls-tree", "-z", commit, "--", *chunk)
            for entry in out.split("\0"):
                meta, _, path = entry.partition("\t")
                parts = meta.split()
                if path and len(parts) == 3 and parts[1] == "blob":
                    found[path] = parts[2]
        return found

    def hash_objects(self, paths: Sequence[str]) -> dict[str, str]:
        """Blob ids the working-tree files would have if committed (clean filters applied)."""
        if not paths:
            return {}
        out = self.text("hash-object", "--stdin-paths", input_bytes="".join(f"{p}\n" for p in paths).encode())
        return dict(zip(paths, out.split(), strict=False))

    def blobs(self, specs: Sequence[str]) -> dict[str, bytes]:
        """Contents of ``<rev>:<path>`` specs via one ``git cat-file --batch`` process."""
        if not specs:
            return {}
        out = self.run("cat-file", "--batch", input_bytes="".join(f"{s}\n" for s in specs).encode())
        contents: dict[str, bytes] = {}
        pos = 0
        for spec in specs:
            end = out.index(b"\n", pos)
            header = out[pos:end].decode(errors="replace").split()
            pos = end + 1
            if len(header) == 3 and header[1] == "blob":
                size = int(header[2])
                contents[spec] = out[pos : pos + size]
                pos += size + 1
        return contents


def _chunks(items: Sequence[str], size: int) -> Iterator[Sequence[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


@dataclass
class WorkingSet:
    branch: str | None
    head: str | None
    base_ref: str | None
    base_commit: str | None
    files: dict[str, dict[str, Any]]

    def report(self, host: str, root: str) -> dict[str, Any]:
        """The body of ``PUT /workspaces/{key}``."""
        return {
            "host": host,
            "root": root,
            "branch": self.branch,
            "head": self.head,
            "base_ref": self.base_ref,
            "base_commit": self.base_commit,
            "files": self.files,
        }

    @property
    def fingerprint(self) -> tuple[Any, ...]:
        """Changes when anything worth re-reporting changes."""
        return (self.branch, self.head, self.base_commit, repr(sorted(self.files.items())))


def resolve_base(git: Git, configured: str | None = None) -> tuple[str | None, str | None]:
    """``(base_ref, merge_base_commit)``; ``(None, None)`` when there is no shared branch to compare with."""
    candidates = [configured] if configured else []
    symbolic = git.value("rev-parse", "--abbrev-ref", "origin/HEAD")
    if symbolic and symbolic != "origin/HEAD":
        candidates.append(symbolic)
    candidates += list(BASE_CANDIDATES)
    for ref in candidates:
        if not ref or git.value("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}") is None:
            continue
        merge_base = git.value("merge-base", "HEAD", ref)
        if merge_base:
            return ref, merge_base
    return None, None


def _upstream(
    git: Git, base_ref: str | None, base_commit: str | None, paths: Sequence[str]
) -> tuple[dict[str, list[Hunk]], dict[str, str]]:
    """When the shared branch moved on since our merge-base: per path, the hunks from our base to its
    tip and the blob id at the tip (files deleted upstream are left out). Empty when up to date."""
    if not (base_ref and base_commit and paths):
        return {}, {}
    tip = git.value("rev-parse", f"{base_ref}^{{commit}}")
    if not tip or tip == base_commit:
        return {}, {}
    try:
        tip_blobs = git.blob_ids(tip, paths)
        changed = [p for p in paths if p in tip_blobs]
        out = git.text("diff", "--no-color", "--no-ext-diff", "--no-renames", "-U0", base_commit, tip, "--", *changed)
    except GitError:
        return {}, {}
    return {d.path: d.hunks for d in parse_diff(out)}, tip_blobs


def _symbols(path: str, content: bytes | None, ranges: Iterable[tuple[int, int]]) -> list[str]:
    if content is None or len(content) > MAX_SYMBOL_BYTES:
        return []
    return symbols_at(content.decode("utf-8", errors="replace"), path, ranges)


def _read(root: str, path: str) -> bytes | None:
    try:
        with open(os.path.join(root, *path.split("/")), "rb") as f:
            return f.read(MAX_SYMBOL_BYTES + 1)
    except OSError:
        return None


def working_set(git: Git, configured_base: str | None = None) -> WorkingSet:
    """Compute the checkout's unmerged changes (see the module docstring)."""
    branch = git.value("rev-parse", "--abbrev-ref", "HEAD")
    head = git.value("rev-parse", "HEAD")
    base_ref, base_commit = resolve_base(git, configured_base)
    against = base_commit or ("HEAD" if head else None)
    diffs: list[FileDiff] = []
    if against:
        diffs = parse_diff(git.text("diff", "--no-color", "--no-ext-diff", "--no-renames", "-U0", against))
    untracked = git.text("ls-files", "--others", "--exclude-standard", "-z").split("\0")
    known = {d.path for d in diffs}
    diffs += [FileDiff(path=p, status="added") for p in untracked if p and p not in known and not build_output(p)]
    diffs = [d for d in diffs if normalize_path(d.path)][:MAX_FILES]

    modified = [d for d in diffs if d.status == "modified"]
    blob_ids = git.blob_ids(against, [d.path for d in modified]) if against and modified else {}
    base_content = git.blobs([f"{against}:{d.path}" for d in modified]) if against else {}
    present = [d.path for d in diffs if d.status != "deleted" and "\n" not in d.path]
    try:
        current_blobs = git.hash_objects(present)
    except GitError:  # e.g. a file vanished between diff and hash: report without content ids
        current_blobs = {}
    tip_hunks, tip_blobs = _upstream(git, base_ref, base_commit, [d.path for d in modified])

    files: dict[str, dict[str, Any]] = {}
    for diff in diffs:
        entry: dict[str, Any] = {"status": diff.status, "ranges": merge_intervals(diff.base_ranges), "symbols": []}
        entry["base_blob"] = blob_ids.get(diff.path)
        entry["blob"] = current_blobs.get(diff.path)
        if diff.status == "modified":
            base_lines = [(a, max(a, b - 1)) for a, b in diff.base_ranges]
            found = _symbols(diff.path, base_content.get(f"{against}:{diff.path}"), base_lines)
            found += [s for s in _symbols(diff.path, _read(git.root, diff.path), diff.new_ranges) if s not in found]
            entry["symbols"] = found[:50]
            if diff.path in tip_blobs:  # behind the shared branch: also say where our lines are on its tip
                entry["tip_blob"] = tip_blobs[diff.path]
                entry["tip_ranges"] = map_ranges(entry["ranges"], tip_hunks.get(diff.path, []))[:MAX_RANGES]
        files[normalize_path(diff.path)] = entry
    return WorkingSet(branch if branch != "HEAD" else None, head, base_ref, base_commit, files)
