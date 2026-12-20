"""Read-only views of the team's work: ``status``, ``who``, ``intents``, ``inbox``, ``decisions``.

Every view takes ``--json`` and then prints the server's response unchanged, for scripts.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from typing import Any

from ...domain import OPEN_INTENT_STATUSES
from ...humanize import ago, until
from ..context import require_project, to_repo_path
from ..output import dump_json, listing, out, section, severity, style
from . import Registry

MAX_ROWS = 10
MAX_SCOPE = 5
INBOX_LIMIT = 100


def register(r: Registry) -> None:
    r.add("status", status, "team status: sessions, intents, claims, hot files", json=True)
    p = r.add("who", who, "who is working on / recently changed a file", json=True)
    p.add_argument("path")
    p = r.add("intents", intents, "list intents", json=True)
    p.add_argument("--all", action="store_true", help="include done/abandoned")
    p = r.add("inbox", inbox, "show (and mark delivered) your notifications", json=True)
    p.add_argument("--all", action="store_true", help="include already delivered")
    p = r.add("decisions", decisions, "list team decisions", json=True)
    p.add_argument("-q", help="search text")
    p.add_argument("--all", action="store_true", help="include superseded")


def _when(ts: float | None) -> str:
    return style.dim(ago(ts, never="-"))


def _scope(intent: Mapping[str, Any]) -> str:
    return f"  {style.dim(listing(intent['scope'], MAX_SCOPE))}" if intent.get("scope") else ""


def status(a: argparse.Namespace) -> int:
    project = require_project()
    st = project.client.status()
    if a.json:
        dump_json(st)
        return 0
    p = st["project"]
    out(
        f"{style.bold(p['name'])} {style.dim(p['id'])}  policy {style.bold(p['settings']['policy'])}  "
        f"you: {style.bold(project.cfg.member or '?')}"
    )

    section("Sessions")
    if not st["sessions"]:
        out(style.dim("  nobody active"))
    for s in st["sessions"]:
        state = style.green(s["status"]) if s["status"] == "active" else style.dim(s["status"])
        branch = f" {style.cyan(s['branch'])}" if s.get("branch") else ""
        out(f"  {style.bold(s['member_name']):<12} {s['agent']}{branch} {state} {_when(s['last_seen'])}")
        if s.get("focus"):
            out(f"    {style.dim('focus:')} {s['focus']}")

    if st["intents"]:
        section("Intents")
        for i in st["intents"]:
            out(f"  [{i['status']}] {style.bold(i['member_name'])}: {i['title']} {style.dim(i['id'])}{_scope(i)}")

    if st["claims"]:
        section("Claims")
        for c in st["claims"]:
            mode = style.red("exclusive") if c["mode"] == "exclusive" else c["mode"]
            symbol = f" :: {c['symbol']}" if c.get("symbol") else ""
            reason = f" — {c['reason']}" if c.get("reason") else ""
            out(
                f"  {c['pattern']}{symbol}  {style.bold(c['member_name'])} {mode}/{c['source']} "
                f"{style.dim(until(c['expires_at']))}{reason}"
            )

    if st["hot_files"]:
        section("Hot files (24h)")
        for h in st["hot_files"][:MAX_ROWS]:
            out(f"  {h['edits']:>4}  {h['path']}  {style.dim(', '.join(h['members']))}")

    if st["decisions"]:
        section("Decisions")
        for d in st["decisions"][:MAX_ROWS]:
            out(f"  • {d['title']} {style.dim('— ' + d['member_name'])}")
    return 0


def who(a: argparse.Namespace) -> int:
    project = require_project()
    h = project.client.file_history(to_repo_path(a.path, project))
    if a.json:
        dump_json(h)
        return 0
    out(style.bold(h["path"]))
    for c in h["claims"]:
        symbol = f" :: {c['symbol']}" if c.get("symbol") else ""
        out(
            f"  claim  {style.bold(c['member_name'])} {c['mode']} on {c['pattern']}{symbol} "
            f"{style.dim(until(c['expires_at']))}"
        )
    for i in h["intents"]:
        out(f"  intent {style.bold(i['member_name'])}: {i['title']} [{i['status']}]")
    for e in h["recent_edits"][:MAX_ROWS]:
        symbols = f" ({listing(e['symbols'], 4)})" if e.get("symbols") else ""
        lines = f"+{e['lines_added']}/-{e['lines_removed']}"
        out(f"  edit   {style.bold(e['member_name'])}{symbols} {lines} {_when(e['created_at'])}")
    if h.get("dependents"):
        out(f"  imported by: {listing(h['dependents'], MAX_ROWS)}")
    if not (h["claims"] or h["intents"] or h["recent_edits"]):
        out(style.dim("  no recorded activity"))
    return 0


def intents(a: argparse.Namespace) -> int:
    items = require_project().client.list_intents(None if a.all else ",".join(OPEN_INTENT_STATUSES))
    if a.json:
        dump_json(items)
        return 0
    if not items:
        out(style.dim("No intents."))
    for i in items:
        state = f"{i['status']}, inferred" if i.get("implicit") else i["status"]
        out(f"{style.dim(i['id'])} [{state}] {style.bold(i['member_name'])}: {i['title']}{_scope(i)}")
    return 0


def inbox(a: argparse.Namespace) -> int:
    notes = require_project().client.notifications(mark_delivered=True, include_delivered=a.all, limit=INBOX_LIMIT)
    if a.json:
        dump_json(notes)
        return 0
    if not notes:
        out(style.dim("Inbox empty."))
    for n in notes:
        out(f"{severity(n['severity'])} {style.bold(n['title'])} {_when(n['created_at'])}")
        if n.get("body"):
            out(f"    {n['body']}")
    return 0


def decisions(a: argparse.Namespace) -> int:
    items = require_project().client.list_decisions(a.q, include_superseded=a.all)
    if a.json:
        dump_json(items)
        return 0
    if not items:
        out(style.dim("No decisions."))
    for d in items:
        tags = f" {style.cyan(' '.join('#' + t for t in d['tags']))}" if d.get("tags") else ""
        state = "" if d["status"] == "active" else style.dim(f" [{d['status']}]")
        byline = style.dim(f"— {d['member_name']}, {ago(d['created_at'], never='-')}")
        out(f"• {style.bold(d['title'])}{tags}{state} {byline}")
        if d.get("body"):
            out(f"    {d['body']}")
    return 0
