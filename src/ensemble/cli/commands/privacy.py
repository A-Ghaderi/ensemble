"""``ensemble privacy``, ``export`` and ``forget``: what you share, a copy of it, and removing it.

* ``privacy`` shows what leaves this machine for this project and lets you change it: how much of each
  prompt teammates see (``--prompts task|full|off``) and whether function headers are shared
  (``--signatures on|off``). Both are kept with your credentials, per project.
* ``export`` writes everything the server stores about you (``--all``, admins: the whole project) as
  JSON.
* ``forget`` removes your activity and messages from the server and retires your name; with git sync it
  also deletes your snapshot from the remote. ``forget NAME`` does it for someone else (admins).
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any

from ...client import git
from ...client.config import cred_key, load_credentials, save_credentials
from ...daemon import gitsync
from ...redact import SHARE_LEVELS, share_level
from ..context import CliError, require_project
from ..output import done, dump_json, out, section, style
from . import Registry

SHOWN = {
    "task": "the sentence of each prompt that says what the task is (≤200 characters; emails, URLs, home "
    "folders and long numbers masked)",
    "full": "up to 1000 characters of each prompt",
    "off": "nothing of your prompts",
}


def register(r: Registry) -> None:
    p = r.add("privacy", privacy, "see and change what you share with your team", json=True)
    p.add_argument("--prompts", choices=SHARE_LEVELS, help="how much of each prompt teammates see")
    p.add_argument("--signatures", choices=("on", "off"), help="share function headers (never bodies)")
    p = r.add("export", export, "download everything the server stores about you (--all: the project)")
    p.add_argument("--all", action="store_true", help="the whole project (admins)")
    p.add_argument("-o", "--out", metavar="FILE", help="write here (default: print)")
    p = r.add("forget", forget, "remove your data from the team server and retire your name")
    p.add_argument("name", nargs="?", help="someone else (admins)")
    p.add_argument("--yes", action="store_true", help="don't ask")


def privacy(a: argparse.Namespace) -> int:
    project = require_project()
    cfg = project.cfg
    if a.prompts or a.signatures:
        creds = load_credentials()
        key = cred_key(cfg.server, cfg.project_id)
        entry = creds.get(key)
        if not isinstance(entry, dict):
            raise CliError("no credentials for this project here: run `ensemble up` or `ensemble join` first")
        prefs = dict(entry.get("prefs") or {})
        if a.prompts:
            prefs["share_prompts"] = a.prompts
        if a.signatures:
            prefs["share_signatures"] = a.signatures == "on"
        entry["prefs"] = prefs
        save_credentials(creds)
        cfg.prefs = prefs
        done("Saved. Agent sessions started from now on use it.")
    level = share_level(cfg.pref("share_prompts", "task"))
    signatures = bool(cfg.pref("share_signatures", True))
    settings = project.client.me()["project"]["settings"]
    if a.json:
        dump_json(
            {
                "prompts": level,
                "signatures": signatures,
                "retention_days": settings.get("retention_days"),
                "server": cfg.server,
            }
        )
        return 0
    section("What leaves this machine")
    out(f"  Prompts: {style.bold(level)}, {SHOWN[level]}")
    example = ", e.g. `def total(items)`, never the body" if signatures else ""
    out(f"  Function headers: {style.bold('on' if signatures else 'off')}{example}")
    out("  Always: file paths, symbol names, line counts, import edges, intents, messages; never code.")
    out("  Secrets (keys, tokens, passwords) are removed before anything is sent.")
    section("Where it goes")
    out(f"  {cfg.server}, kept {settings.get('retention_days', 90):g} days (decisions are kept until removed)")
    if gitsync.team_settings(cfg.root or "."):
        out("  Git sync: also to the remote's refs/ensemble/v1/… refs, readable by anyone who can read the repo")
    out()
    out(style.dim("  Change: ensemble privacy --prompts task|full|off --signatures on|off"))
    out(style.dim("  A copy of your data: ensemble export · remove it: ensemble forget"))
    return 0


def export(a: argparse.Namespace) -> int:
    data = require_project().client.export(everything=a.all)
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    if not a.out:
        out(text.rstrip())
        return 0
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    rows = sum(len(v) for v in data["data"].values())
    done(f"Wrote {rows} records to {a.out} (readable only by you)")
    return 0


def forget(a: argparse.Namespace) -> int:
    project = require_project()
    client, conf = project.client, project.cfg
    whom = a.name or conf.member
    if not a.yes:
        answer = input(
            f"Remove {whom}'s activity and messages from {conf.server} and retire the name? "
            "This can't be undone. Type the name to confirm: "
        )
        if answer.strip() != whom:
            raise CliError("not confirmed: nothing removed")
    result: dict[str, Any] = client.forget(a.name or "")
    removed = sum(result["removed"].values())
    done(f"Removed {removed} records of {result['member']}; what remains is shown as {result['now_shown_as']}")
    remote = gitsync.sync_remote(conf, conf.root or ".")
    if remote and not a.name and conf.root:
        ref = f"{gitsync.REF_PREFIX}{conf.member}"
        if git.run("push", "--no-verify", remote, f":{ref}", cwd=conf.root, timeout=30) is not None:
            done(f"Deleted your git sync snapshot ({ref}) from {remote}")
        else:
            out(style.yellow(f"! Could not delete {ref} from {remote}: run `git push {remote} :{ref}`"))
    if not a.name:
        out(style.dim("  This checkout's token no longer works: `ensemble uninstall` removes the hooks."))
    return 0
