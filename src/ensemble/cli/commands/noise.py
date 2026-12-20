"""``ensemble mute`` / ``unmute``: stop warnings you don't want, for a while.

A mute names a path or glob, a teammate, a kind of warning, or several of these (a warning must match
all of them). It is personal and it ends by itself. A refused edit is never muted. See
:mod:`ensemble.server.services.noise`, which also explains auto-quiet.
"""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Mapping
from typing import Any

from ...humanize import until
from ..context import CliError, require_project, to_repo_path
from ..output import done, dump_json, out, section, style
from . import Registry

KINDS = ("edit", "intent", "claim", "dependency", "semantic", "merge")
UNITS = {"m": 1, "h": 60, "d": 24 * 60}
DEFAULT = "4h"


def register(r: Registry) -> None:
    p = r.add("mute", mute, "stop warnings about a path, a teammate or a kind, for a while", json=True)
    p.add_argument("path", nargs="?", metavar="PATH", help="a file, folder or glob, e.g. docs/** (optional)")
    p.add_argument("--from", dest="member", metavar="NAME", help="only warnings about this teammate's work")
    p.add_argument("--kind", choices=KINDS, help="only this kind of warning")
    p.add_argument("--for", dest="duration", default=DEFAULT, metavar="TIME", help=f"30m, 4h, 2d (default {DEFAULT})")
    p.add_argument("--list", action="store_true", help="show your mutes, and kinds the team has quieted")
    p = r.add("unmute", unmute, "remove a mute (ensemble mute --list shows their numbers)")
    p.add_argument("id", nargs="?", type=int, metavar="ID")
    p.add_argument("--all", action="store_true", help="remove every mute of yours")


def minutes(text: str) -> float:
    """``"30m"`` → 30, ``"4h"`` → 240, ``"2d"`` → 2880; a bare number is minutes."""
    found = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([mhd]?)\s*", text.lower())
    if not found:
        raise CliError(f"--for takes a time like 30m, 4h or 2d, not {text!r}")
    return float(found[1]) * UNITS[found[2] or "m"]


def describe(m: Mapping[str, Any]) -> str:
    parts = []
    if m.get("kind"):
        parts.append(f"{m['kind']} warnings")
    else:
        parts.append("warnings")
    if m.get("about"):
        parts.append(f"about {m['about']}'s work")
    if m.get("path"):
        parts.append(f"on {m['path']}")
    return " ".join(parts)


def mute(a: argparse.Namespace) -> int:
    project = require_project()
    client = project.client
    if a.list or not (a.path or a.member or a.kind):
        return _list(client, a.json)
    path = ""
    if a.path:
        path = to_repo_path(a.path, project)
        if os.path.isdir(a.path):
            path = path.rstrip("/") + "/**"
    made = client.mute(path, a.member or "", a.kind or "", minutes(a.duration))
    if a.json:
        dump_json(made)
        return 0
    done(f"Muted {describe(made)} (mute {made['id']}, ends {until(made['ends_at'])})")
    out(style.dim("  A refused edit still shows. Undo: ensemble unmute " + str(made["id"])))
    return 0


def _list(client: Any, as_json: bool) -> int:
    mutes = client.mutes()
    summary = client.feedback_summary()
    quiet = summary.get("quiet", [])
    if as_json:
        dump_json({"mutes": mutes, "quiet": quiet})
        return 0
    section("Your mutes")
    if not mutes:
        out(style.dim("  none  (mute something: ensemble mute docs/** --for 2h)"))
    for m in mutes:
        out(f"  {style.bold(str(m['id'])):<4} {describe(m)}  {style.dim('ends ' + until(m['ends_at']))}")
    section("Quieted for the team")
    if not quiet:
        out(style.dim("  none"))
    for kind in quiet:
        out(f"  {kind}: low and medium warnings stopped (most ratings said not useful in the last 14 days)")
    if quiet:
        out(style.dim("  An admin can turn this off: ensemble settings --auto-quiet off"))
    return 0


def unmute(a: argparse.Namespace) -> int:
    client = require_project().client
    if a.id is None and not a.all:
        raise CliError("say which mute to remove (ensemble mute --list shows them), or --all")
    removed = int(client.unmute(None if a.all else a.id)["removed"])
    done(f"Removed {removed} mute{'' if removed == 1 else 's'}" if a.all else f"Removed mute {a.id}")
    return 0
