"""``ensemble report``: what Ensemble did for you this week, and what it cost.

What a team needs to decide whether to keep Ensemble on, from two sources:

* **this checkout's ledger** (:mod:`ensemble.client.ledger`, never sent anywhere): how much context the
  hooks and MCP tools added to your agents, the warnings and blocks they were shown before an edit and
  whether the warned edit was then made, and how each ``ensemble land`` ended;
* **the team server**: where work collided (the digest) and what agents did after warnings (the
  feedback summary: messaged the teammate, asked for a handoff, changed their plan, or the conflict came
  true anyway).

A conflict counts as *predicted* when you were warned or blocked before an edit, or a merge conflict was
predicted between you and a teammate. It counts as *avoided* when you later landed that file without
a conflict, and as *happened* when landing it conflicted. None of this proves cause; the report says
what it measured, not more. Teammates' strings are shown through :func:`ensemble.untrusted.clean`.
"""

from __future__ import annotations

import argparse
import os
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from ...client import ApiError, Unreachable, ledger
from ...humanize import ago
from ...untrusted import clean
from ..context import CliError, require_project
from ..output import dump_json, out, style
from . import Registry
from .land import CONFLICT, LANDED, NEEDS_APPROVAL, NO_TURN, REMOVED_IN_USE, TESTS_FAILED, USES_YOUR_CHANGE

DAY: Final = 86400.0
CHARS_PER_TOKEN: Final = 4.0
"""A rough rule for English and code; good enough to compare weeks, not to bill."""
DEFAULT_PRICE: Final = 3.0
"""US dollars per million input tokens for the estimate (``--price``)."""
FOLLOW_WINDOW: Final = 600.0
"""A warned edit counts as made if the same session edited that file within this many seconds."""
CAUGHT: Final = (REMOVED_IN_USE, USES_YOUR_CHANGE, NEEDS_APPROVAL)
"""``land`` exit codes where Ensemble stopped a landing that git would have let through."""
SHOWN: Final = 12
EVENT_NAMES: Final = {
    "session-start": "session briefings",
    "user-prompt-submit": "team updates with prompts",
    "pre-tool-use": "checks before edits",
    "post-tool-use": "updates after edits",
    "stop": "reminders at stop",
}


def register(r: Registry) -> None:
    p = r.add("report", report_cmd, "what Ensemble did for you this week, and what it cost", json=True)
    p.add_argument("--days", type=float, default=7.0, help="how far back (default: 7, at most 31)")
    p.add_argument(
        "--price", type=float, default=DEFAULT_PRICE, metavar="USD",
        help=f"dollars per million input tokens, for the cost estimate (default: {DEFAULT_PRICE:g})",
    )  # fmt: skip
    p.add_argument(
        "--share", action="store_true",
        help="safe to send outside the team: names become you/teammate-N, file paths file-N.ext",
    )  # fmt: skip


# --------------------------------------------------------------------------- building the report


def _local_path(path: str, repo: str | None) -> str:
    """A server path in this checkout's terms (multi-repo projects prefix paths with the repo's name)."""
    return path.removeprefix(f"{repo}/") if repo else path


def _context(entries: Sequence[Mapping[str, Any]], price: float) -> dict[str, Any]:
    by: dict[str, int] = {}
    messages = 0
    for e in entries:
        chars = int(e.get("chars") or 0)
        if not chars:
            continue
        name = "MCP tool results" if e["kind"] == "mcp" else EVENT_NAMES.get(str(e.get("event")), str(e.get("event")))
        by[name] = by.get(name, 0) + chars
        messages += 1
    chars = sum(by.values())
    tokens = round(chars / CHARS_PER_TOKEN)
    return {
        "messages": messages,
        "chars": chars,
        "tokens": tokens,
        "cost_usd": round(tokens / 1e6 * price, 4),
        "price_per_mtok": price,
        "by_source": [
            {"source": k, "tokens": round(v / CHARS_PER_TOKEN)} for k, v in sorted(by.items(), key=lambda kv: -kv[1])
        ],
    }


def _checks(hooks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    edits = [e for e in hooks if e.get("edit")]
    warned = [e for e in hooks if e.get("decision") == "warn"]
    blocked = [e for e in hooks if e.get("decision") == "deny"]

    def made(w: Mapping[str, Any]) -> bool:
        return any(
            e["path"] == w["path"]
            and 0 <= e["at"] - w["at"] <= FOLLOW_WINDOW
            and (not w.get("session") or e.get("session") == w.get("session"))
            for e in edits
        )

    dropped = [w for w in warned if not made(w)]
    return {
        "checked": sum(1 for e in hooks if e.get("decision")),
        "edits": len(edits),
        "warned": len(warned),
        "warned_files": len({w["path"] for w in warned}),
        "warned_not_made": len(dropped),
        "blocked": len(blocked),
    }


def _landings(lands: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    codes = [int(e.get("code", -1)) for e in lands]
    return {
        "attempts": len(lands),
        "landed": codes.count(LANDED),
        "rebase_conflicts": codes.count(CONFLICT),
        "caught_by_ensemble": sum(1 for c in codes if c in CAUGHT),
        "tests_failed": codes.count(TESTS_FAILED),
        "no_turn": codes.count(NO_TURN),
    }


def _predictions(
    me: str | None,
    collisions: Iterable[Mapping[str, Any]],
    hooks: Sequence[Mapping[str, Any]],
    lands: Sequence[Mapping[str, Any]],
    repo: str | None,
) -> list[dict[str, Any]]:
    """Each file a conflict was predicted on for *me*, earliest first, with what became of it."""
    found: dict[str, dict[str, Any]] = {}

    def add(path: str, at: float, kind: str, others: Iterable[str]) -> None:
        if not path:
            return
        p = found.setdefault(path, {"path": path, "at": at, "kinds": set(), "with": set()})
        p["at"] = min(p["at"], at)
        p["kinds"].add(kind)
        p["with"].update(o for o in others if o and o != me)

    for c in collisions:
        actor, others, kind = c.get("actor"), list(c.get("others") or []), str(c.get("kind"))
        mine = actor == me if kind in ("warned", "blocked") else (actor == me or me in others)
        if me and mine:
            add(_local_path(str(c.get("path") or ""), repo), float(c.get("at") or 0), kind, [*others, str(actor or "")])
    for e in hooks:
        if e.get("decision") in ("warn", "deny"):
            add(str(e.get("path") or ""), float(e["at"]), "warned" if e["decision"] == "warn" else "blocked", [])

    out: list[dict[str, Any]] = []
    for p in sorted(found.values(), key=lambda p: p["at"]):
        later = [e for e in lands if e["at"] >= p["at"] and p["path"] in (e.get("files") or [])]
        if any(p["path"] in (e.get("conflicted") or []) for e in later):
            outcome = "happened"
        elif any(int(e.get("code", -1)) in CAUGHT for e in later):
            outcome = "caught at landing"
        elif any(int(e.get("code", -1)) == LANDED for e in later):
            outcome = "avoided"
        else:
            outcome = "not landed yet"
        out.append({"path": p["path"], "at": p["at"], "kinds": sorted(p["kinds"]), "with": sorted(p["with"]),
                    "outcome": outcome})  # fmt: skip
    return out


def _team(digest: Mapping[str, Any] | None, feedback: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if digest is None and feedback is None:
        return None
    team: dict[str, Any] = {}
    if feedback is not None:
        team["warnings"] = {
            k: int(feedback.get(k) or 0) for k in ("warnings", "shown", "acted", "collided", "rated", "not_useful")
        }
    if digest is not None:
        kinds: dict[str, int] = {}
        for c in digest.get("collisions") or []:
            kinds[str(c.get("kind"))] = kinds.get(str(c.get("kind")), 0) + 1
        team["collisions"] = kinds
        team["collisions_truncated"] = bool(digest.get("truncated"))
        team["flagged"] = int(digest.get("flagged") or 0)
        team["members"] = [
            {"name": clean(m.get("name"), 60), "edits": int(m.get("edits") or 0),
             "intents_done": len(m.get("intents_done") or [])}
            for m in digest.get("members") or []
        ]  # fmt: skip
    return team


def build(
    entries: Iterable[Mapping[str, Any]],
    *,
    me: str | None,
    since: float,
    until: float,
    price: float = DEFAULT_PRICE,
    digest: Mapping[str, Any] | None = None,
    feedback: Mapping[str, Any] | None = None,
    repo: str | None = None,
) -> dict[str, Any]:
    """The report as data: pure, so tests can feed it a ledger and server answers directly."""
    window = [e for e in entries if since <= float(e.get("at") or 0) <= until]
    hooks = [e for e in window if e.get("kind") == "hook"]
    lands = [e for e in window if e.get("kind") == "land"]
    shown = [e for e in window if e.get("kind") in ("hook", "mcp")]
    predictions = _predictions(me, (digest or {}).get("collisions") or [], hooks, lands, repo)
    outcomes = [p["outcome"] for p in predictions]
    return {
        "since": since,
        "until": until,
        "member": me,
        "context": _context(shown, price),
        "checks": _checks(hooks),
        "landings": _landings(lands),
        "conflicts": {
            "predicted": len(predictions),
            "avoided": outcomes.count("avoided"),
            "caught_at_landing": outcomes.count("caught at landing"),
            "happened": outcomes.count("happened"),
            "not_landed_yet": outcomes.count("not landed yet"),
            "files": predictions,
        },
        "team": _team(digest, feedback),
    }


def anonymize(r: Mapping[str, Any]) -> dict[str, Any]:
    """*r* with nothing that identifies the team or its code: the member is "you", teammates are
    teammate-1, -2 … in order of appearance, and each file is file-N with its extension kept."""
    names: dict[str, str] = {}
    files: dict[str, str] = {}
    me = r.get("member")

    def who(name: Any) -> str:
        if name == me:
            return "you"
        return names.setdefault(str(name), f"teammate-{len(names) + 1}")

    def where(path: str) -> str:
        ext = os.path.splitext(path)[1].lower()
        ext = ext if ext.isascii() and ext[1:].isalnum() and len(ext) <= 6 else ""
        return files.setdefault(path, f"file-{len(files) + 1}{ext}")

    out = dict(r, member="you" if me else None)
    conflicts = dict(r["conflicts"])
    conflicts["files"] = [
        {**f, "path": where(f["path"]), "with": [who(n) for n in f["with"]]} for f in conflicts["files"]
    ]
    out["conflicts"] = conflicts
    team = r.get("team")
    if team is not None:
        team = dict(team)
        if "members" in team:
            team["members"] = [dict(m, name=who(m["name"])) for m in team["members"]]
        out["team"] = team
    return out


# --------------------------------------------------------------------------- showing it


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def render(r: Mapping[str, Any]) -> list[str]:
    days = round((r["until"] - r["since"]) / DAY)
    lines = [style.bold(f"Ensemble report: the last {_n(days, 'day')}") + style.dim("  (this checkout and your team)")]
    ctx, checks, lands, conflicts = r["context"], r["checks"], r["landings"], r["conflicts"]

    lines += ["", style.bold("Conflicts")]
    if conflicts["predicted"]:
        lines.append(
            f"  {conflicts['predicted']} predicted for you: {conflicts['avoided']} avoided "
            f"(landed without a conflict), {conflicts['caught_at_landing']} caught by `land`, "
            f"{conflicts['happened']} happened anyway, {conflicts['not_landed_yet']} not landed yet"
        )
        for p in conflicts["files"][-SHOWN:]:
            who = f" with {', '.join(clean(w, 60) for w in p['with'])}" if p["with"] else ""
            lines.append(
                f"    {clean(p['path'], 120)}  {'/'.join(p['kinds'])}{who}, {ago(p['at'], r['until'])} → {p['outcome']}"
            )
    else:
        lines.append(style.dim("  None predicted for you."))

    lines += ["", style.bold("Warnings before an edit")]
    if checks["checked"]:
        lines.append(
            f"  {_n(checks['checked'], 'edit')} checked: {checks['warned']} warned "
            f"(about {_n(checks['warned_files'], 'file')}), {checks['blocked']} blocked by a teammate's claim"
        )
        if checks["warned"]:
            lines.append(
                f"  After a warning, the agent did not make that edit {checks['warned_not_made']} of "
                f"{checks['warned']} times"
            )
    else:
        lines.append(style.dim("  No edits checked in this checkout."))

    lines += ["", style.bold("Landings")]
    if lands["attempts"]:
        lines.append(
            f"  {_n(lands['attempts'], '`land` run')}: {lands['landed']} landed, "
            f"{lands['rebase_conflicts']} stopped at a rebase conflict, {lands['caught_by_ensemble']} stopped by "
            "Ensemble's checks, "
            f"{lands['tests_failed']} by tests"
        )
    else:
        lines.append(style.dim("  No `ensemble land` runs in this checkout."))

    lines += ["", style.bold("What it cost")]
    if ctx["messages"]:
        lines.append(
            f"  ≈{ctx['tokens']:,} tokens of context added to your agents in {_n(ctx['messages'], 'message')}, "
            f"≈${ctx['cost_usd']:.2f} at ${ctx['price_per_mtok']:g} per million input tokens"
        )
        lines.append("  " + ", ".join(f"{s['source']} {s['tokens']:,}" for s in ctx["by_source"]))
        lines.append(style.dim("  First reads only: later turns re-read this context, mostly from the prompt cache."))
    else:
        lines.append(style.dim("  Nothing added to your agents' context in this checkout."))

    team = r["team"]
    lines += ["", style.bold("The team")]
    if team is None:
        lines.append(style.dim("  The team server didn't answer: only this checkout's numbers above."))
        return lines
    if "warnings" in team:
        w = team["warnings"]
        lines.append(
            f"  {_n(w['warnings'], 'warning')}; after {w['shown']} shown, agents acted on {w['acted']} "
            f"(messaged, asked for a handoff, changed their plan) and {w['collided']} came true as a predicted "
            "merge conflict"
        )
        if w["rated"]:
            lines.append(f"  {w['rated']} rated by the people warned: {w['not_useful']} not useful")
    if "collisions" in team:
        c = team["collisions"]
        lines.append(
            f"  {_n(c.get('merge', 0), 'merge conflict')} predicted, {_n(c.get('blocked', 0), 'edit')} blocked, "
            f"{c.get('warned', 0)} warned, {c.get('handoff', 0)} handoffs asked"
            + (" (the latest only)" if team["collisions_truncated"] else "")
        )
        if team["flagged"]:
            lines.append(
                style.yellow(f"  {team['flagged']} teammate texts flagged as possible attempts to instruct agents")
            )
        for m in team["members"][:SHOWN]:
            lines.append(f"    {m['name']}: {_n(m['edits'], 'edit')}, {_n(m['intents_done'], 'intent')} done")
    return lines


def report_cmd(a: argparse.Namespace) -> int:
    if not 0 < a.days <= 31:
        raise CliError("--days must be between 0 and 31")
    if a.price < 0:
        raise CliError("--price can't be negative")
    project = require_project()
    until = time.time()
    since = until - a.days * DAY
    digest = feedback = None
    try:
        digest = project.client.digest(a.days * 24)
        feedback = project.client.feedback_summary(a.days)
    except (Unreachable, ApiError):
        pass  # the local half still says something
    r = build(
        ledger.read(project.root, since), me=project.cfg.member, since=since, until=until, price=a.price,
        digest=digest, feedback=feedback, repo=project.cfg.repo,
    )  # fmt: skip
    if getattr(a, "share", False):
        r = anonymize(r)
    if a.json:
        dump_json(r)
        return 0
    for line in render(r):
        out(line)
    return 0


__all__ = ["build", "register", "render"]
