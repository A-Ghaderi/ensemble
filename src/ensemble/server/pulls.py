"""Pull-request review: what a PR's reviewers should know about the rest of the team's work (pure).

A pull request is turned into the same shape a local daemon reports (:class:`~.records.FileChange`
per file, from GitHub's compare API), so it goes through the same merge prediction as everyone's
checkouts, plus the claims and intents other members hold on the files it touches.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from ..codeintel import signatures
from ..domain import Policy, severity_rank
from ..paths import matches, normalize_path
from .merges import describe_lines, predict
from .records import ClaimRecord, FileChange, IntentRecord, PullFinding, PullRecord, WorkspaceRecord
from .semantic import SemanticOverlap

COMMENT_MARKER: Final = "<!-- ensemble:pull-review -->"
CHECK_NAME: Final = "Ensemble"
MAX_LISTED: Final = 25
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_HUNK_CONTEXT = re.compile(r"^@@[^@]*@@\s*(.*)$", re.M)
_DEFINED = re.compile(r"\b(?:def|class|function|func|fn|interface|struct|enum|trait|type)\s+([A-Za-z_$][\w$]*)")
MAX_PULL_SIGNATURES: Final = 30
PULL_ID_PREFIX: Final = "pull:"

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
            changes[path]["symbols"] = hunk_symbols(patch)
        else:  # binary, or a diff too large for GitHub to include: lines unknown
            binary = int(entry.get("changes") or 0) == 0
            changes[path] = _change("binary" if binary else "modified", [], base_blobs.get(path), blob)
    return changes


def _change(status: Any, ranges: list[list[int]], base_blob: str | None, blob: str | None) -> FileChange:
    return {"status": status, "ranges": ranges, "symbols": [], "base_blob": base_blob, "blob": blob}


def hunk_symbols(patch: str) -> list[str]:
    """The functions a diff's hunks are in (git's ``@@ … @@ def name(`` context), plus those it defines."""
    names: list[str] = []
    texts = _HUNK_CONTEXT.findall(patch) + [line[1:] for line in patch.splitlines() if line.startswith("+")]
    for text in texts:
        for name in _DEFINED.findall(text):
            if name not in names:
                names.append(name)
    return names[:20]


def added_signatures(files: Iterable[Mapping[str, Any]]) -> list[str]:
    """Headers of the definitions a pull request adds or rewrites (from the ``+`` lines of its patches)."""
    found: list[str] = []
    for entry in files:
        patch, path = entry.get("patch"), str(entry.get("filename") or "")
        if not isinstance(patch, str) or not path:
            continue
        added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+"))
        for header in signatures(added, path):
            if header not in found:
                found.append(header)
        if len(found) >= MAX_PULL_SIGNATURES:
            break
    return found[:MAX_PULL_SIGNATURES]


def pull_label(pull: PullRecord) -> str:
    return f"PR #{pull['number']}" + (f" (@{pull['author']})" if pull["author"] else "")


def pull_workspace(pull: PullRecord) -> WorkspaceRecord:
    """Another open pull request, in the shape of a checkout's report, for merge prediction."""
    return {
        "id": f"{PULL_ID_PREFIX}{pull['number']}",
        "project_id": pull["project_id"],
        "member_id": f"{PULL_ID_PREFIX}{pull['number']}",
        "member_name": pull_label(pull),
        "key": f"{PULL_ID_PREFIX}{pull['number']}",
        "host": "github",
        "root": "",
        "branch": pull["head_ref"],
        "base_ref": pull["base_ref"],
        "base_commit": None,
        "head": pull["head_sha"],
        "files": dict(pull["changes"]),
        "updated_at": pull["updated_at"],
    }


def pull_intent(pull: PullRecord, owner: str | None = None) -> IntentRecord:
    """A pull request in the shape of an intent, for the semantic judge."""
    paths = [p for p, change in pull["changes"].items() if change["status"] != "deleted"]
    return {
        "id": f"{PULL_ID_PREFIX}{pull['number']}",
        "project_id": pull["project_id"],
        "member_id": f"{PULL_ID_PREFIX}{pull['number']}",
        "member_name": owner or pull_label(pull),
        "session_id": None,
        "title": f"{pull_label(pull)}: {pull['title']}",
        "description": pull["body"][:2000],
        "scope": paths[:50],
        "symbols": sorted({s for change in pull["changes"].values() for s in change["symbols"]})[:30],
        "status": "active",
        "handoff_note": None,
        "created_at": pull["updated_at"],
        "updated_at": pull["updated_at"],
        "implicit": False,
        "signatures": list(pull["signatures"]),
    }


def semantic_findings(overlaps: Sequence[SemanticOverlap], others: Sequence[IntentRecord]) -> list[PullFinding]:
    """The judge's verdicts as findings: no file of their own, so they name the other work instead."""
    by_id = {o["id"]: o for o in others}
    findings: list[PullFinding] = []
    for overlap in overlaps:
        other = by_id.get(overlap["intent_id"])
        if other is None:
            continue
        pull = other["id"].startswith(PULL_ID_PREFIX)
        what = other["title"] if pull else f'{other["member_name"]}\'s "{other["title"]}"'
        if other.get("implicit"):
            what += " (in progress, inferred)"
        findings.append(
            {
                "path": "",
                "kind": "semantic",
                "severity": overlap["severity"],
                "member": other["member_name"],
                "message": f"Similar or conflicting work: {what}. {overlap['reason']}",
            }
        )
    return findings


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
    certain = [f for f in findings if f["kind"] != "semantic"]  # a model's guess never blocks a merge
    if policy == "strict" and any(severity_rank(f["severity"]) >= severity_rank("high") for f in certain):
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


def _cell(text: str) -> str:
    """Safe in a Markdown table cell: one line, no column breaks, no @mentions (which notify people)."""
    return " ".join(text.split()).replace("|", "\\|").replace("@", "@\u200b")


def _table(findings: Sequence[PullFinding]) -> str:
    rows = ["| | File | Who | What |", "|---|---|---|---|"]
    icons = {"block": "⛔", "high": "🔴", "medium": "🟠", "low": "🟡", "info": "⚪"}
    for f in findings[:MAX_LISTED]:
        where = f"`{f['path']}`" if f["path"] else "—"
        rows.append(f"| {icons.get(f['severity'], '⚪')} | {where} | {_cell(f['member'])} | {_cell(f['message'])} |")
    if len(findings) > MAX_LISTED:
        rows.append(f"| | | | …and {len(findings) - MAX_LISTED} more |")
    return "\n".join(rows)
