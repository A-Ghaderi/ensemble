"""Pull-request review: what a PR's reviewers should know about the rest of the team's work (pure).

A pull request is turned into the same shape a local daemon reports (:class:`~.records.FileChange`
per file, from GitHub's compare API), so it goes through the same merge prediction as everyone's
checkouts, plus the claims and intents other members hold on the files it touches.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from ..domain import Policy, Severity, severity_rank
from ..paths import matches, normalize_path
from .merges import describe_lines, predict
from .records import ClaimRecord, FileChange, IntentRecord, PullFinding, WorkspaceRecord

COMMENT_MARKER: Final = "<!-- ensemble:pull-review -->"
CHECK_NAME: Final = "Ensemble"
MAX_LISTED: Final = 25
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

Conclusion = str
"""A GitHub check-run conclusion: ``success``, ``neutral`` or ``failure``."""


def ranges_from_patch(patch: str) -> list[list[int]]:
    """Changed base lines of a unified diff (with context) as ``[start, end)`` intervals, 1-based;
    ``start == end`` marks an insertion before line ``start`` (the daemon's convention)."""
    ranges: list[list[int]] = []
    old = 0
    run_start: int | None = None  # first removed line of the current change block
    inserted = False
    for line in patch.splitlines():
        hunk = _HUNK.match(line)
        if hunk:
            _flush(ranges, run_start, old, inserted)
            run_start, inserted = None, False
            old = int(hunk.group(1))
            if hunk.group(2) == "0":
                old += 1  # "-a,0": the insertion comes after line a
            continue
        if line.startswith("-"):
            if run_start is None:
                run_start = old
            old += 1
        elif line.startswith("+"):
            inserted = True
        elif line.startswith(" ") or line == "":
            _flush(ranges, run_start, old, inserted)
            run_start, inserted = None, False
            old += 1
        # "\ No newline at end of file" and anything else: ignored
    _flush(ranges, run_start, old, inserted)
    return ranges


def _flush(ranges: list[list[int]], run_start: int | None, old: int, inserted: bool) -> None:
    if run_start is not None:
        ranges.append([run_start, old])
    elif inserted:
        ranges.append([old, old])


def pull_changes(files: Iterable[Mapping[str, Any]], base_blobs: Mapping[str, str]) -> dict[str, FileChange]:
    """GitHub compare-API file entries → per-path changes (renames become a delete plus an add)."""
    changes: dict[str, FileChange] = {}
    for entry in files:
        path = normalize_path(str(entry.get("filename") or ""))
        if not path:
            continue
        status = entry.get("status")
        patch = entry.get("patch")
        blob = entry.get("sha") if isinstance(entry.get("sha"), str) else None
        if status == "renamed":
            previous = normalize_path(str(entry.get("previous_filename") or ""))
            if previous:
                changes[previous] = _change("deleted", [], base_blobs.get(previous), None)
            changes[path] = _change("added", [], None, blob)
        elif status == "added":
            changes[path] = _change("added", [], None, blob)
        elif status == "removed":
            changes[path] = _change("deleted", [], base_blobs.get(path), None)
        elif isinstance(patch, str):
            changes[path] = _change("modified", ranges_from_patch(patch), base_blobs.get(path), blob)
        else:  # binary, or a diff too large for GitHub to include: lines unknown
            binary = int(entry.get("changes") or 0) == 0
            changes[path] = _change("binary" if binary else "modified", [], base_blobs.get(path), blob)
    return changes


def _change(status: Any, ranges: list[list[int]], base_blob: str | None, blob: str | None) -> FileChange:
    return {"status": status, "ranges": ranges, "symbols": [], "base_blob": base_blob, "blob": blob}


def review(
    changes: Mapping[str, FileChange],
    *,
    author_id: str | None,
    head_ref: str,
    claims: Sequence[ClaimRecord],
    intents: Sequence[IntentRecord],
    workspaces: Sequence[WorkspaceRecord],
) -> list[PullFinding]:
    """Other members' claims, intents and unmerged work that this pull request runs into.

    The PR author's own work never counts against them; nor does the checkout the PR was pushed from
    (same branch), since that is the PR itself.
    """
    findings: list[PullFinding] = []
    paths = sorted(changes)
    for claim in claims:
        if claim["member_id"] == author_id:
            continue
        for path in paths:
            if matches(claim["pattern"], path):
                exclusive = claim["mode"] == "exclusive"
                what = f"symbol `{claim['symbol']}` in " if claim["symbol"] else ""
                findings.append(
                    {
                        "path": path,
                        "kind": "claim",
                        "severity": "high" if exclusive else "medium",
                        "member": claim["member_name"],
                        "message": f"{claim['member_name']} holds {'an exclusive' if exclusive else 'a'} claim on "
                        f"{what}`{claim['pattern']}`" + (f": {claim['reason']}" if claim["reason"] else ""),
                    }
                )
    for intent in intents:
        if intent["member_id"] == author_id:
            continue
        touched = [p for p in paths if any(matches(pattern, p) for pattern in intent["scope"])]
        for path in touched[:5]:
            findings.append(
                {
                    "path": path,
                    "kind": "intent",
                    "severity": "low",
                    "member": intent["member_name"],
                    "message": f'In scope of {intent["member_name"]}\'s ongoing work: "{intent["title"]}"',
                }
            )
    others = [w for w in workspaces if w["member_id"] != author_id and w["branch"] != head_ref]
    mine: WorkspaceRecord = {
        "id": "pull-request",
        "project_id": "",
        "member_id": author_id or "",
        "member_name": "this pull request",
        "key": "pull-request",
        "host": "github",
        "root": "",
        "branch": head_ref,
        "base_ref": None,
        "base_commit": None,
        "head": None,
        "files": dict(changes),
        "updated_at": 0.0,
    }
    for risk in predict(mine, others):
        findings.append(
            {
                "path": risk["path"],
                "kind": "merge",
                "severity": risk["severity"],
                "member": risk["member"],
                "message": _merge_message(risk["kind"], risk["member"], risk["branch"], risk["mine"], risk["theirs"]),
            }
        )
    findings.sort(key=lambda f: (-severity_rank(f["severity"]), f["path"], f["kind"]))
    return findings


def _merge_message(kind: str, who: str, branch: str | None, mine: list[list[int]], theirs: list[list[int]]) -> str:
    where = f" on `{branch}`" if branch else ""
    if kind == "lines":
        return (
            f"Changes {describe_lines(mine)}, which overlap {who}'s unmerged {describe_lines(theirs)}{where}: "
            "whichever merges second will conflict."
        )
    phrases = {
        "symbols": f"{who} changed the same function(s){where}, from an older base: likely conflict",
        "delete_modify": f"Deleted here but changed by {who}{where} (or the other way round): delete/modify conflict",
        "add_add": f"{who} created the same file with different contents{where}: add/add conflict",
        "binary": f"{who} also changed this binary file{where}: git can't merge it",
    }
    return phrases.get(kind, f"{who} also changed this file{where}: possible conflict")


def conclusion(findings: Sequence[PullFinding], policy: Policy) -> Conclusion:
    """``success`` when nothing was found; ``failure`` for high-severity findings under the ``strict``
    policy (so a required check blocks the merge); otherwise ``neutral`` (informative, never blocking)."""
    if not findings:
        return "success"
    worst: Severity = findings[0]["severity"]
    if policy == "strict" and severity_rank(worst) >= severity_rank("high"):
        return "failure"
    return "neutral"


def check_output(findings: Sequence[PullFinding], result: Conclusion) -> dict[str, str]:
    """Title and Markdown summary of the check run."""
    if not findings:
        return {
            "title": "No conflicts with the team's work",
            "summary": "No teammate claims, declared work or unmerged changes overlap this pull request.",
        }
    high = sum(1 for f in findings if severity_rank(f["severity"]) >= severity_rank("high"))
    title = f"{len(findings)} overlap{'s' if len(findings) != 1 else ''} with the team's work" + (
        f" ({high} high)" if high else ""
    )
    lead = "Merging is blocked by project policy (strict)." if result == "failure" else ""
    return {"title": title, "summary": "\n\n".join(p for p in (lead, _table(findings)) if p)}


def comment_body(findings: Sequence[PullFinding]) -> str:
    """The sticky PR comment (always starts with :data:`COMMENT_MARKER` so it can be found again)."""
    if not findings:
        return f"{COMMENT_MARKER}\n✅ **Ensemble**: the overlaps reported earlier are resolved."
    return (
        f"{COMMENT_MARKER}\n**Ensemble** found work by teammates that overlaps this pull request:\n\n"
        f"{_table(findings)}\n\n"
        "<sub>Updated automatically as the team's work changes. Coordinate with the people listed "
        "before merging.</sub>"
    )


def _table(findings: Sequence[PullFinding]) -> str:
    rows = ["| | File | Who | What |", "|---|---|---|---|"]
    icons = {"block": "⛔", "high": "🔴", "medium": "🟠", "low": "🟡", "info": "⚪"}
    for f in findings[:MAX_LISTED]:
        message = f["message"].replace("|", "\\|")
        rows.append(f"| {icons.get(f['severity'], '⚪')} | `{f['path']}` | {f['member']} | {message} |")
    if len(findings) > MAX_LISTED:
        rows.append(f"| | | | …and {len(findings) - MAX_LISTED} more |")
    return "\n".join(rows)
