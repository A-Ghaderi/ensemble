"""The conflict engine: pure functions over already-loaded state.

Given a path (and the symbols an edit will touch) plus the live state of everyone else's work,
decide ``allow`` / ``warn`` / ``deny`` and explain why in language an agent can act on. Nothing in
this module reads the database or the clock, which keeps it trivially testable.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from ..domain import EXTERNAL_EDIT_TOOL, ConflictKind, Decision, Policy, Severity, severity_rank
from ..humanize import ago, until
from ..paths import any_symbol_overlap, is_test_file, matches, patterns_overlap, symbols_overlap
from ..untrusted import quote, with_notice
from .merges import describe_lines
from .records import (
    CheckResultDict,
    ClaimRecord,
    ConflictDict,
    DependentActivity,
    EditRecord,
    IntentOverlap,
    IntentRecord,
    WorkingChange,
)

CONTEXT_LIMIT = 6
"""Conflicts listed in an agent-facing context block before summarising the rest."""


@dataclass
class Conflict:
    kind: ConflictKind
    severity: Severity
    member: str
    session_id: str | None
    message: str
    at: float
    intent_id: str | None = None
    claim_id: str | None = None
    pattern: str | None = None
    symbol: str | None = None
    path: str | None = None

    def to_dict(self) -> ConflictDict:
        out: ConflictDict = {
            "kind": self.kind,
            "severity": self.severity,
            "member": self.member,
            "message": self.message,
            "at": self.at,
        }
        for key in ("session_id", "intent_id", "claim_id", "pattern", "symbol", "path"):
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        return out


@dataclass
class CheckResult:
    path: str
    decision: Decision = "allow"
    conflicts: list[Conflict] = field(default_factory=list)
    context: str = ""
    work: dict[str, str] = field(default_factory=dict)
    """What each teammate in a same-code conflict is working on (their live intent's title), by name."""

    def to_dict(self) -> CheckResultDict:
        return {
            "path": self.path,
            "decision": self.decision,
            "conflicts": [c.to_dict() for c in self.conflicts],
            "context": self.context,
        }


def owned_by(item: Mapping[str, Any], session_id: str | None, member_id: str) -> bool:
    """Whether *item* is the caller's own work (and so never conflicts with the caller).

    Work belongs to the calling session; for session-less callers, to the calling member. Work done
    without a session (e.g. a claim taken from the CLI) belongs to the member as a whole, so it never
    collides with that member's own agent sessions.
    """
    if item.get("member_id") == member_id and not item.get("session_id"):
        return True
    if session_id:
        return bool(item.get("session_id") == session_id)
    return bool(item.get("member_id") == member_id)


def _who(member_name: str, same_member: bool) -> str:
    return "your other agent session" if same_member else member_name


# --------------------------------------------------------------------------- per-kind rules


def _claim_conflict(claim: ClaimRecord, path: str, symbols: Sequence[str], member_id: str, now: float) -> Conflict:
    who = _who(claim["member_name"], claim["member_id"] == member_id)
    held_symbol = claim.get("symbol")
    symbol_hit = not held_symbol or not symbols or any(symbols_overlap(held_symbol, s) for s in symbols)
    target = f"`{claim['pattern']}`" + (f" :: `{held_symbol}`" if held_symbol else "")
    why = f" — {quote(claim.get('reason'), 200)}" if claim.get("reason") else ""
    mine = f" ({', '.join(symbols[:3])})" if symbols else ""

    severity: Severity
    if claim["mode"] == "exclusive" and symbol_hit:
        severity = "block"
        message = f"{who} holds an EXCLUSIVE claim on {target}{why} (expires {until(claim['expires_at'], now)})."
    elif claim["mode"] == "exclusive":
        severity = "low"
        message = f"{who} holds an exclusive claim on {target}{why}; your edit touches different symbols{mine}."
    elif symbol_hit and held_symbol:
        severity = "high"
        message = f"{who} is actively working on {target}{why}."
    elif symbol_hit:
        severity = "low" if claim["source"] == "auto" else "medium"
        message = f"{who} has claimed {target}{why}."
    else:
        severity = "low"
        message = f"{who} is working on {target}{why}; different symbols than yours{mine}."
    return Conflict(
        "claim",
        severity,
        claim["member_name"],
        claim.get("session_id"),
        message,
        claim["created_at"],
        intent_id=claim.get("intent_id"),
        claim_id=claim["id"],
        pattern=claim["pattern"],
        symbol=held_symbol,
        path=path,
    )


@dataclass
class _EditRun:
    """One session's recent edits to a file, merged."""

    member_id: str
    member_name: str
    session_id: str | None
    at: float
    symbols: list[str]


def _edit_runs(edits: Sequence[EditRecord], path: str, session_id: str | None, member_id: str) -> list[_EditRun]:
    runs: dict[str, _EditRun] = {}
    for edit in sorted(edits, key=lambda e: e["created_at"]):
        if owned_by(edit, session_id, member_id) or edit["path"] != path:
            continue
        key = edit.get("session_id") or edit["member_id"]
        run = runs.setdefault(
            key, _EditRun(edit["member_id"], edit["member_name"], edit.get("session_id"), edit["created_at"], [])
        )
        run.at = edit["created_at"]
        run.symbols.extend(s for s in edit.get("symbols") or [] if s not in run.symbols)
    return list(runs.values())


def _edit_conflict(run: _EditRun, path: str, symbols: Sequence[str], member_id: str, now: float) -> Conflict:
    who = _who(run.member_name, run.member_id == member_id)
    when = ago(run.at, now)
    overlap = any_symbol_overlap(symbols, run.symbols)
    severity: Severity
    if overlap:
        common = [s for s in run.symbols if any(symbols_overlap(s, x) for x in symbols)]
        which = f" `{', '.join(common[:3])}`" if common else ""
        severity = "high"
        message = (
            f"{who} edited the same code{which} in `{path}` {when}. "
            "Re-read the file before editing and keep their change."
        )
    elif overlap is None and not is_test_file(path):
        theirs = f" `{', '.join(run.symbols[:4])}`" if run.symbols else ""
        severity, message = "medium", f"{who} edited `{path}`{theirs} {when}. Re-read the file before editing."
    elif overlap is None:  # tests are added side by side all the time; clashing lines show as merge risk
        theirs = f" `{', '.join(run.symbols[:4])}`" if run.symbols else ""
        severity, message = "low", f"{who} also edited the test file `{path}`{theirs} {when}."
    else:
        theirs = f" `{', '.join(run.symbols[:4])}`" if run.symbols else ""
        severity, message = "low", f"{who} edited other parts of `{path}`{theirs} {when}."
    return Conflict(
        "edit",
        severity,
        run.member_name,
        run.session_id,
        message,
        run.at,
        symbol=run.symbols[0] if run.symbols else None,
        path=path,
    )


def _intent_conflict(intent: IntentRecord, path: str, symbols: Sequence[str], member_id: str) -> Conflict | None:
    hit = next((p for p in intent.get("scope") or [] if matches(p, path)), None)
    if hit is None:
        return None
    their_symbols = intent.get("symbols") or []
    severity: Severity = "low" if any_symbol_overlap(symbols, their_symbols) is False else "medium"
    who = _who(intent["member_name"], intent["member_id"] == member_id)
    detail = f" (symbols {', '.join(their_symbols[:4])})" if their_symbols else ""
    message = f"{who} is working on {quote(intent['title'], 160)}, which covers `{hit}`{detail}."
    return Conflict(
        "intent",
        severity,
        intent["member_name"],
        intent.get("session_id"),
        message,
        intent["updated_at"],
        intent_id=intent["id"],
        pattern=hit,
        path=path,
    )


def _dependency_conflict(activity: DependentActivity, path: str, member_id: str) -> Conflict:
    who = _who(activity["member_name"], activity["member_id"] == member_id)
    message = (
        f"`{activity['path']}` imports `{path}` and {who} is working on it — keep the interface compatible "
        "or tell them (send_message)."
    )
    return Conflict(
        "dependency",
        "low",
        activity["member_name"],
        activity.get("session_id"),
        message,
        activity["at"],
        path=activity["path"],
    )


def _merge_conflict(change: WorkingChange, path: str, symbols: Sequence[str], member_id: str) -> Conflict | None:
    """Someone's unmerged work (another checkout) on this file: will editing it conflict at merge time?"""
    who = "your other checkout" if change["member_id"] == member_id else change["member_name"]
    branch = f" on branch `{change['branch']}`" if change["branch"] else ""
    severity: Severity
    if change["status"] == "deleted":
        severity = "high"
        message = f"{who} deleted `{path}`{branch} (not merged yet). Changing it will conflict at merge."
    elif change["status"] == "binary":
        severity = "high"
        message = f"{who} changed the binary file `{path}`{branch} (not merged yet); git can't merge two versions."
    else:
        overlap = any_symbol_overlap(symbols, change["symbols"])
        if overlap is False:
            return None  # different functions: git normally merges these cleanly
        if overlap:
            shared = [s for s in change["symbols"] if any(symbols_overlap(s, x) for x in symbols)]
            severity = "high"
            message = (
                f"{who} has unmerged changes to `{', '.join(shared[:3])}` in `{path}`{branch}. Editing the same "
                "code here will conflict when both branches merge: coordinate first, or build on their branch."
            )
        else:
            severity = "medium"
            message = (
                f"{who} has unmerged changes in `{path}`{branch} ({describe_lines(change['ranges'])}). "
                "Overlapping edits will conflict at merge."
            )
    return Conflict("merge", severity, change["member_name"], None, message, change["updated_at"], path=path)


# --------------------------------------------------------------------------- evaluation


def evaluate(
    *,
    path: str,
    symbols: Sequence[str],
    member_id: str,
    session_id: str | None,
    policy: Policy,
    claims: Sequence[ClaimRecord],
    edits: Sequence[EditRecord],
    intents: Sequence[IntentRecord],
    dependent_activity: Sequence[DependentActivity],
    now: float,
    working_changes: Sequence[WorkingChange] = (),
    work: Sequence[IntentRecord] = (),
) -> CheckResult:
    """Everything that collides with editing *path* (touching *symbols*), and the resulting decision.
    *work* is everyone's live intents, inferred ones too: they only say what a colliding teammate is
    doing, so the agent can tell a clash from the same task asked twice."""
    # What the person did by hand in their own editor is theirs: it never warns their own agents.
    by_hand = [e for e in edits if e["member_id"] == member_id and e.get("tool") == EXTERNAL_EDIT_TOOL]
    hand_sessions = {e.get("session_id") for e in by_hand}
    found: list[Conflict] = [
        _claim_conflict(c, path, symbols, member_id, now)
        for c in claims
        if not owned_by(c, session_id, member_id)
        and matches(c["pattern"], path)
        and not (c["member_id"] == member_id and c["source"] == "auto" and c.get("session_id") in hand_sessions)
    ]
    agent_edits = [e for e in edits if e not in by_hand]
    found += [
        _edit_conflict(run, path, symbols, member_id, now)
        for run in _edit_runs(agent_edits, path, session_id, member_id)
    ]
    for intent in intents:
        if not owned_by(intent, session_id, member_id):
            conflict = _intent_conflict(intent, path, symbols, member_id)
            if conflict is not None:
                found.append(conflict)
    seen: set[tuple[str, str]] = set()
    for activity in dependent_activity:
        key = (activity["member_id"], activity["path"])
        if owned_by(activity, session_id, member_id) or key in seen:
            continue
        seen.add(key)
        found.append(_dependency_conflict(activity, path, member_id))

    for change in working_changes:
        conflict = _merge_conflict(change, path, symbols, member_id)
        if conflict is not None:
            found.append(conflict)

    conflicts = _drop_redundant(found, claims)
    conflicts.sort(key=lambda c: (-severity_rank(c.severity), -c.at))
    result = CheckResult(path=path, decision=decide(conflicts, policy), conflicts=conflicts)
    result.work = their_work(conflicts, work, session_id, member_id)
    result.context = render_context(result)
    return result


SAME_CODE: Final = frozenset({"merge", "edit", "claim"})


def their_work(
    conflicts: Sequence[Conflict], intents: Sequence[IntentRecord], session_id: str | None, member_id: str
) -> dict[str, str]:
    """The title of the live intent behind each same-code conflict (its session's, else its member's
    latest), by member name."""
    out: dict[str, str] = {}
    mine = [i for i in intents if not owned_by(i, session_id, member_id)]
    for c in conflicts:
        if c.kind not in SAME_CODE or c.severity != "high" or c.member in out:
            continue
        theirs = [i for i in mine if i["member_name"] == c.member]
        same_session = [i for i in theirs if c.session_id and i.get("session_id") == c.session_id]
        pick = max(same_session or theirs, key=lambda i: i["updated_at"], default=None)
        if pick is not None and pick["title"].strip():
            out[c.member] = pick["title"]
    return out


def _drop_redundant(conflicts: list[Conflict], claims: Sequence[ClaimRecord]) -> list[Conflict]:
    """Drop signals that add nothing for the reader: an intent already represented by one of its
    claims; a session's implicit lease already represented by that session's recent edit; and, when a
    person has both a recent edit and unmerged work on the file, the less severe of the two (the merge
    warning on a tie, since it explains the lasting risk)."""
    claimed_intents = {c.intent_id for c in conflicts if c.kind == "claim" and c.intent_id}
    editing_sessions = {c.session_id for c in conflicts if c.kind == "edit"}
    auto_claims = {c["id"] for c in claims if c["source"] == "auto"}
    merge_rank = {c.member: severity_rank(c.severity) for c in conflicts if c.kind == "merge"}
    edit_rank = {c.member: severity_rank(c.severity) for c in conflicts if c.kind == "edit"}
    return [
        c
        for c in conflicts
        if not (c.kind == "intent" and c.intent_id in claimed_intents)
        and not (c.kind == "claim" and c.claim_id in auto_claims and c.session_id in editing_sessions)
        and not (c.kind == "edit" and merge_rank.get(c.member, -1) >= severity_rank(c.severity))
        and not (c.kind == "merge" and edit_rank.get(c.member, -1) > severity_rank(c.severity))
    ]


def decide(conflicts: Sequence[Conflict], policy: Policy) -> Decision:
    """advisory never denies; guarded denies on ``block``; strict denies on ``high`` and above."""
    if not conflicts:
        return "allow"
    if policy == "advisory":
        return "warn"
    top = max(severity_rank(c.severity) for c in conflicts)
    threshold = severity_rank("high" if policy == "strict" else "block")
    return "deny" if top >= threshold else "warn"


def render_context(result: CheckResult, limit: int = CONTEXT_LIMIT) -> str:
    """The text injected into the agent's context alongside the decision."""
    if not result.conflicts:
        return ""
    denied = result.decision == "deny"
    lines = [
        f"[Ensemble] Edit to `{result.path}` blocked by team coordination:"
        if denied
        else f"[Ensemble] Heads-up before editing `{result.path}`:"
    ]
    lines += [f"- ({c.severity}) {c.message}" for c in result.conflicts[:limit]]
    if len(result.conflicts) > limit:
        lines.append(f"- …and {len(result.conflicts) - limit} more.")
    if result.work:
        lines += [f"- {who} is working on {quote(title, 160)}." for who, title in result.work.items()]
        lines.append(
            "Same code, so maybe the same work: if theirs already does what your task needs (the same fix "
            "or feature, asked for in other words), don't build it again: wait for it to land (`git fetch`), "
            "build on it, and tell them with `send_message`. If the tasks differ, go ahead and keep their change."
        )
    if denied:
        lines.append(
            "Do not work around this. Options: work on something else, ask the holder with the "
            "`request_handoff` / `send_message` tools of the ensemble MCP server, or ask the user."
        )
    return with_notice("\n".join(lines))


# --------------------------------------------------------------------------- intents


_SHARED_LOG = re.compile(
    r"(^|/)(changes|changelog|history|news|release[-_]?notes)(\.(md|rst|txt|adoc|markdown))?$"
    r"|(^|/)(changelog\.d|changes\.d|newsfragments|\.changeset)/",
    re.IGNORECASE,
)


def append_only(pattern: str) -> bool:
    """Files nearly every change appends to (changelogs, release notes, news fragments).

    Two intents both touching one says nothing about whether they collide, so it does not count as an
    overlap (it would make every intent overlap every other, burying real signal). Merge prediction
    still covers them: concurrent appends do conflict in git.
    """
    return bool(_SHARED_LOG.search(pattern.strip("*")))


def intent_overlaps(
    *, intent: IntentRecord, others: Sequence[IntentRecord], claims: Sequence[ClaimRecord]
) -> list[IntentOverlap]:
    """Structural overlaps between a (new or updated) intent and others' intents and claims."""
    found: list[IntentOverlap] = []
    scope = intent["scope"]
    own_session = intent.get("session_id")

    for other in others:
        if other["id"] == intent["id"] or (own_session and other.get("session_id") == own_session):
            continue
        shared = sorted(
            {
                theirs
                for mine in scope
                for theirs in other["scope"]
                if patterns_overlap(mine, theirs) and not (append_only(mine) and append_only(theirs))
            }
        )
        if not shared:
            continue
        symbol_overlap = any_symbol_overlap(intent["symbols"], other["symbols"])
        severity: Severity = "low" if symbol_overlap is False else ("high" if symbol_overlap else "medium")
        found.append(
            {
                "kind": "intent",
                "severity": severity,
                "member": other["member_name"],
                "member_id": other["member_id"],
                "session_id": other.get("session_id"),
                "intent_id": other["id"],
                "title": other["title"],
                "patterns": shared[:5],
                "message": f"Overlaps {other['member_name']}'s intent {quote(other['title'], 160)} on "
                f"{', '.join(f'`{p}`' for p in shared[:3])}.",
            }
        )

    for claim in claims:
        if own_session and claim.get("session_id") == own_session:
            continue
        if claim.get("intent_id") == intent["id"] or not any(patterns_overlap(p, claim["pattern"]) for p in scope):
            continue
        exclusive = claim["mode"] == "exclusive"
        if not exclusive and append_only(claim["pattern"]):
            continue
        why = f" — {quote(claim.get('reason'), 200)}" if claim.get("reason") else ""
        found.append(
            {
                "kind": "claim",
                "severity": "block" if exclusive else "low",
                "member": claim["member_name"],
                "member_id": claim["member_id"],
                "session_id": claim.get("session_id"),
                "claim_id": claim["id"],
                "pattern": claim["pattern"],
                "message": f"{claim['member_name']} holds {'an' if exclusive else 'a'} {claim['mode']} claim "
                f"on `{claim['pattern']}`{why}.",
            }
        )

    found.sort(key=lambda f: -severity_rank(f["severity"]))
    return found
