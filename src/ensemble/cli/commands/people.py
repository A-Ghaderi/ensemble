"""People in the loop: ``approvals``, ``approve``, ``digest`` and ``panel`` (what VS Code's panel shows).

Teammates' text shown here passes through :func:`ensemble.untrusted.clean`: one line, no control or
invisible characters (no terminal escapes, no right-to-left tricks), chat-role markup defused.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Mapping, Sequence
from typing import Any, Final

from ...client import ApiError, Unreachable, approvals
from ...client.config import load_config
from ...client.landing import land_settings, save_land_settings
from ...daemon import gitsync
from ...humanize import ago
from ...untrusted import clean
from ..context import CliError, project_root, require_project
from ..output import done, dump_json, me, out, section, style
from . import Registry

PANEL_INBOX: Final = 30
PANEL_SESSIONS: Final = 30
TEXT: Final = 300
REFUSED_FOR_AGENTS: Final = 3
"""Exit code of ``ensemble approve`` run from an agent's shell."""


def register(r: Registry) -> None:
    p = r.add("approvals", approvals_cmd, "interface changes on this branch that a person approves", json=True)
    p.add_argument("--base", metavar="REF", help="compare with REF (default: where this branch left its upstream)")
    p.add_argument("--require", choices=("on", "off"), help="make `land` wait for approval (team-wide, team.json)")
    p = r.add("approve", approve_cmd, "approve your agents' changes to interfaces other files use (people only)")
    p.add_argument("ids", nargs="*", metavar="ID", help="the changes to approve (default: all pending, after asking)")
    p.add_argument("--base", metavar="REF", help="compare with REF (default: where this branch left its upstream)")
    p.add_argument("--yes", action="store_true", help="don't ask again (the panel asked already)")
    p = r.add("digest", digest_cmd, "what each teammate's agents did, and where their work collided", json=True)
    p.add_argument("--hours", type=float, default=24.0, help="how far back (default: 24)")
    r.add("panel", panel_cmd, "everything VS Code's Ensemble panel shows, in one call", json=True)


# --------------------------------------------------------------------------- approvals


def _base(root: str, given: str | None) -> str:
    if given:
        return given
    team = gitsync.team_settings(root)
    base = approvals.default_base(root, team["remote"] if team else "origin")
    if not base:
        raise CliError("this branch has no upstream to compare with: pass --base REF")
    return base


def _found(root: str, given: str | None) -> list[approvals.InterfaceChange]:
    return approvals.changes(root, _base(root, given))


def approvals_cmd(a: argparse.Namespace) -> int:
    root = project_root()
    if a.require:
        if approvals.run_by_agent():
            out(style.red("✗ Only a person changes whether interface changes need approval."))
            return REFUSED_FOR_AGENTS
        path = save_land_settings(root, **{approvals.SETTING: a.require == "on"})
        state = "now waits for" if a.require == "on" else "no longer waits for"
        done(f"`land` {state} a person's approval of interface changes ({os.path.relpath(path, root)}: commit it)")
        return 0
    found = _found(root, a.base)
    required = bool(land_settings(root).get(approvals.SETTING))
    if a.json:
        dump_json({"required": required, "changes": [c.to_dict() for c in found]})
        return 0
    if not found:
        out(style.dim("No changes to interfaces other files use on this branch."))
        return 0
    section("Interface changes other files use" + ("" if required else " (approval not required here)"))
    for c in found:
        mark = style.green("approved") if c.approved else style.yellow("waiting")
        out(f"  [{c.id}] {mark} {approvals.describe(c)}")
    if any(not c.approved for c in found):
        out(f"\nApprove them with `{me()} approve` (or in VS Code's Ensemble panel).")
    return 0


def approve_cmd(a: argparse.Namespace) -> int:
    marker = approvals.run_by_agent()
    if marker:
        out(
            style.red("✗ Agents can't approve interface changes")
            + f" ({marker} is set: this looks like an agent's shell). Ask your user: they approve in VS Code's "
            f"Ensemble panel or by running `{me()} approve` in their own terminal."
        )
        return REFUSED_FOR_AGENTS
    root = project_root()
    found = approvals.pending(_found(root, a.base))
    if a.ids:
        wanted = set(a.ids)
        unknown = wanted - {c.id for c in found}
        if unknown:
            raise CliError(f"no pending change {', '.join(sorted(unknown))}: see `{me()} approvals`")
        found = [c for c in found if c.id in wanted]
    if not found:
        out(style.dim("Nothing waits for approval."))
        return 0
    for c in found:
        out(f"  [{c.id}] {approvals.describe(c)}")
    if not a.yes:
        if not sys.stdin.isatty():
            raise CliError("approving needs you to confirm: run it in a terminal, or pass --yes")
        answer = input(f"Approve {'this change' if len(found) == 1 else f'these {len(found)} changes'}? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            out("Nothing approved.")
            return 1
    approvals.approve(root, found)
    done(f"Approved {len(found)} change{'s' if len(found) != 1 else ''}; `{me()} land` can push them now")
    return 0


# --------------------------------------------------------------------------- digest


def _digest_text(d: Mapping[str, Any]) -> list[str]:
    hours = max(1, round((d["until"] - d["since"]) / 3600))
    lines = [f"Ensemble digest: the last {hours} hours"]
    if not d["members"] and not d["collisions"]:
        return [*lines, "", "Nothing happened."]
    lines += ["", "What each person's agents did:"]
    for m in d["members"]:
        parts = [f"{m['edits']} edit{'s' if m['edits'] != 1 else ''}"]
        if m["intents_started"]:
            parts.append(f"{m['intents_started']} task(s) started")
        if m["intents_done"]:
            parts.append(f"{len(m['intents_done'])} finished")
        if m["messages"]:
            parts.append(f"{m['messages']} message(s)")
        lines.append(f"  {clean(m['name'], 60)}: {', '.join(parts)}")
        for title in m["intents_done"][:5]:
            lines.append(f"    done: {clean(title, 120)}")
        if m["files"]:
            lines.append(f"    files: {', '.join(clean(f, 120) for f in m['files'][:5])}")
    names = {"blocked": "blocked", "warned": "warned", "merge": "merge conflict predicted", "handoff": "handoff asked"}
    lines += ["", f"Where work collided ({len(d['collisions'])}):"]
    if not d["collisions"]:
        lines.append("  nowhere")
    for c in d["collisions"][-20:]:
        with_ = f" with {', '.join(clean(o, 60) for o in c['others'])}" if c["others"] else ""
        lines.append(f"  {names.get(c['kind'], c['kind'])}: {clean(c['actor'], 60)}{with_} on {clean(c['path'], 160)}")
    if d.get("flagged"):
        lines += ["", f"{d['flagged']} teammate text(s) were flagged as possible instructions to agents."]
    return lines


def digest_cmd(a: argparse.Namespace) -> int:
    if not 0 < a.hours <= 24 * 31:
        raise CliError("--hours must be between 0 and 744")
    d = require_project().client.digest(a.hours)
    if a.json:
        dump_json(d)
        return 0
    for line in _digest_text(d):
        out(line)
    return 0


# --------------------------------------------------------------------------- panel


def _sessions(status: Mapping[str, Any], me_id: str | None, now: float) -> list[dict[str, Any]]:
    intents: dict[str | None, list[str]] = {}
    for i in status.get("intents") or []:
        intents.setdefault(i.get("session_id"), []).append(clean(i.get("title"), 160))
    rows = []
    for s in (status.get("sessions") or [])[:PANEL_SESSIONS]:
        if s.get("status") == "ended":
            continue
        rows.append(
            {
                "id": s["id"],
                "member": clean(s.get("member_name"), 60),
                "mine": s.get("member_id") == me_id,
                "agent": clean(s.get("agent"), 40),
                "status": clean(s.get("status"), 20),
                "branch": clean(s.get("branch"), 80),
                "focus": clean(s.get("focus"), TEXT),
                "seen": ago(s.get("last_seen"), now),
                "intents": intents.get(s["id"], [])[:5],
            }
        )
    return rows


def _inbox(notes: Sequence[Mapping[str, Any]], now: float) -> list[dict[str, Any]]:
    rows = []
    for n in notes[:PANEL_INBOX]:
        ref = n.get("ref") or {}
        sender = ref.get("from") or ref.get("by")
        rows.append(
            {
                "id": n["id"],
                "kind": clean(n.get("kind"), 40),
                "severity": clean(n.get("severity"), 20),
                "title": clean(n.get("title"), 200),
                "body": clean(n.get("body"), TEXT),
                "from": clean(sender, 60) if sender else None,
                "path": clean(ref.get("path"), 200) if ref.get("path") else None,
                "when": ago(n.get("created_at"), now),
            }
        )
    return rows


def panel_cmd(a: argparse.Namespace) -> int:
    root = project_root()
    cfg = load_config(root)
    now = time.time()
    result: dict[str, Any] = {"member": cfg.member, "online": False, "team": [], "inbox": []}
    try:
        project = require_project()
        status = project.client.status()
        me_id = project.client.me()["member"]["id"]
        result["project"] = clean(status["project"]["name"], 80)
        result["team"] = _sessions(status, me_id, now)
        # peek: the agents still get these notices; the panel only shows them
        result["inbox"] = _inbox(project.client.notifications(limit=PANEL_INBOX), now)
        result["online"] = True
    except (CliError, ApiError, Unreachable) as e:
        result["error"] = clean(str(e), 300)
    required = bool(land_settings(root).get(approvals.SETTING))
    try:
        found = _found(root, None)
    except CliError:
        found = []
    result["approvals"] = {"required": required, "changes": [_shown(c) for c in found]}
    if a.json:
        dump_json(result)
        return 0
    out(f"{len(result['team'])} session(s), {len(result['inbox'])} unread, {len(found)} interface change(s)")
    return 0


def _shown(c: approvals.InterfaceChange) -> dict[str, Any]:
    d = c.to_dict()
    d["before"] = clean(c.before, TEXT)
    d["after"] = clean(c.after, TEXT) if c.after is not None else None
    return d
