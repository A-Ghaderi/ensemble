"""Merge-conflict prediction: pure functions over two workspaces' unmerged changes.

Each workspace reports, per changed file, the base lines it changed (``[start, end)`` intervals in
the coordinates of the file at its merge-base), the symbols it touched, and the git blob id of the
file at that base. From two such reports we predict what ``git merge`` will do with the file:

* **Identical results** (equal blob ids of the current contents): git merges them cleanly, whatever
  the changes.
* **Same base version** (equal base blob ids): line numbers are directly comparable. Git's three-way
  merge conflicts when two changed regions overlap *or touch* (no unchanged line between them),
  including two insertions at the same place. We report those as ``certain``.
* **Different base versions, one side up to date**: the side that is behind also reports its lines
  mapped onto the shared branch's tip; if that tip is the other side's base, lines are compared there
  (``likely``: the mapping is approximate where upstream changed nearby lines).
* **Otherwise**: lines are not comparable, so we fall back to symbols. The same function changed on
  both sides is ``likely`` to conflict; a file changed on both sides with no symbol information is
  ``possible``; different functions are not reported.
* **Whole-file cases**: both sides added the same path, one deleted what the other changed, or a
  binary file changed on both sides.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..domain import Confidence, MergeRiskKind, Severity, severity_rank
from ..paths import symbols_overlap
from .records import FileChange, MergeRisk, WorkspaceRecord

Interval = Sequence[int]


def touches(a: Interval, b: Interval) -> bool:
    """Whether two changed regions overlap or are adjacent (git conflicts on both)."""
    return a[0] <= b[1] and b[0] <= a[1]


def overlapping(mine: Sequence[Interval], theirs: Sequence[Interval]) -> tuple[list[list[int]], list[list[int]]]:
    """The intervals on each side that touch some interval on the other side."""
    hit_mine = [list(a) for a in mine if any(touches(a, b) for b in theirs)]
    hit_theirs = [list(b) for b in theirs if any(touches(a, b) for a in mine)]
    return hit_mine, hit_theirs


def describe_lines(intervals: Sequence[Interval], limit: int = 3) -> str:
    """``lines 40–60, 72`` / ``an insertion before line 12``."""
    parts: list[str] = []
    for start, end in intervals[:limit]:
        if end <= start:
            parts.append(f"insertion at {start}")
        elif end - start == 1:
            parts.append(str(start))
        else:
            parts.append(f"{start}–{end - 1}")
    more = f" (+{len(intervals) - limit} more)" if len(intervals) > limit else ""
    return "lines " + ", ".join(parts) + more if parts else "the file"


def _shared_symbols(a: FileChange, b: FileChange) -> list[str]:
    return sorted({x for x in a["symbols"] for y in b["symbols"] if symbols_overlap(x, y)})


@dataclass(frozen=True)
class _Verdict:
    kind: MergeRiskKind
    confidence: Confidence
    severity: Severity
    symbols: list[str]
    mine: list[list[int]]
    theirs: list[list[int]]
    """The intervals reported on each side (for line conflicts: the touching ones, in shared coordinates)."""
    tip: bool = False
    """Lines were compared on the shared branch's tip (one side's merge-base is behind it)."""


def _shared_version(a: FileChange, b: FileChange) -> tuple[list[list[int]], list[list[int]], bool] | None:
    """Both sides' changed lines on a version of the file they share: ``(mine, theirs, exact)``.

    Exact when both merge-bases hold the same file; otherwise via a side's ranges mapped onto the shared
    branch's tip (when it is behind and has fetched): approximate where upstream changed nearby lines.
    """
    options_a = [(a["base_blob"], a["ranges"], True)]
    options_b = [(b["base_blob"], b["ranges"], True)]
    if a.get("tip_blob"):
        options_a.append((a.get("tip_blob"), a.get("tip_ranges", []), False))
    if b.get("tip_blob"):
        options_b.append((b.get("tip_blob"), b.get("tip_ranges", []), False))
    for blob_a, ranges_a, exact_a in options_a:
        for blob_b, ranges_b, exact_b in options_b:
            if blob_a and blob_a == blob_b:
                return ranges_a, ranges_b, exact_a and exact_b
    return None


def _judge(a: FileChange, b: FileChange) -> _Verdict | None:
    """How a file changed on both sides will merge, from *a*'s side; ``None`` for a clean merge."""
    sa, sb = a["status"], b["status"]
    whole = (a["ranges"], b["ranges"])
    if sa == "deleted" and sb == "deleted":
        return None
    if a.get("blob") and a.get("blob") == b.get("blob") and "deleted" not in (sa, sb):
        return None  # both sides end with identical content: git merges that cleanly
    if "deleted" in (sa, sb):
        return _Verdict("delete_modify", "certain", "high", [], *whole)
    if sa == "added" and sb == "added":
        known = bool(a.get("blob") and b.get("blob"))  # and different, or we'd have returned above
        return _Verdict("add_add", "certain" if known else "likely", "high", [], *whole)
    if "binary" in (sa, sb):
        return _Verdict("binary", "certain", "high", [], *whole)
    shared = _shared_symbols(a, b)
    common = _shared_version(a, b)
    if common is not None:
        mine, theirs, exact = common
        hit_mine, hit_theirs = overlapping(mine, theirs)
        if not hit_mine:
            return None
        return _Verdict("lines", "certain" if exact else "likely", "high", shared, hit_mine, hit_theirs, not exact)
    if shared:
        return _Verdict("symbols", "likely", "high", shared, *whole)
    if a["symbols"] and b["symbols"]:
        return None  # different functions in different base versions: git usually merges these
    return _Verdict("file", "possible", "medium", [], *whole)


def _message(path: str, who: str, branch: str | None, verdict: _Verdict, mine: FileChange) -> str:
    where = f" (branch `{branch}`)" if branch else ""
    kind = verdict.kind
    if kind == "lines":
        coordinates = " (on the shared branch's latest version)" if verdict.tip else ""
        outcome = "git will conflict" if verdict.confidence == "certain" else "git will very likely conflict"
        return (
            f"Your {describe_lines(verdict.mine)} of `{path}` overlap {who}'s unmerged "
            f"{describe_lines(verdict.theirs)}{where}{coordinates}: {outcome} when both are merged."
        )
    if kind == "symbols":
        names = ", ".join(f"`{s}`" for s in verdict.symbols[:3])
        return f"You and {who}{where} both changed {names} in `{path}` (from different base versions): likely conflict."
    if kind == "delete_modify":
        if mine["status"] == "deleted":
            return f"You deleted `{path}` but {who}{where} changed it: delete/modify conflict at merge."
        return f"{who}{where} deleted `{path}`, which you changed: delete/modify conflict at merge."
    if kind == "add_add":
        return f"You and {who}{where} both created `{path}` with different contents: add/add conflict at merge."
    if kind == "binary":
        return f"You and {who}{where} both changed the binary file `{path}`: git can't merge it."
    return f"You and {who}{where} both changed `{path}` since different base versions: possible conflict."


def predict(mine: WorkspaceRecord, others: Sequence[WorkspaceRecord]) -> list[MergeRisk]:
    """Conflicts expected between *mine* and each other workspace, most severe first."""
    risks: list[MergeRisk] = []
    for other in others:
        if other["id"] == mine["id"]:
            continue
        who = "your other checkout" if other["member_id"] == mine["member_id"] else other["member_name"]
        for path in sorted(mine["files"].keys() & other["files"].keys()):
            a, b = mine["files"][path], other["files"][path]
            verdict = _judge(a, b)
            if verdict is None:
                continue
            risks.append(
                {
                    "path": path,
                    "kind": verdict.kind,
                    "confidence": verdict.confidence,
                    "severity": verdict.severity,
                    "member": other["member_name"],
                    "member_id": other["member_id"],
                    "workspace_id": other["id"],
                    "branch": other["branch"],
                    "mine": verdict.mine,
                    "theirs": verdict.theirs,
                    "symbols": verdict.symbols,
                    "message": _message(path, who, other["branch"], verdict, a),
                }
            )
    risks.sort(key=lambda r: (-severity_rank(r["severity"]), r["path"]))
    return risks
