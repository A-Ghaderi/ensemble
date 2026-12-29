"""Commands that change shared state or gate work: claims, intents, messages, decisions, ``check``, settings."""

from __future__ import annotations

import argparse
import os
from typing import Any

from ...client import git
from ...domain import INTENT_CLAIM_MODES, POLICIES, ClaimMode
from ...humanize import until
from ...paths import normalize_path, to_repo_pattern
from ..context import CliError, Project, agent_session, as_agent, require_project, to_repo_path
from ..output import BAD, OK, done, dump_json, err, out, severity, style
from . import Registry

CHECK_BATCH_SIZE = 500
GIT_TIMEOUT = 10.0
SETTINGS_FLAGS = (
    "policy",
    "recent_edit_minutes",
    "auto_claim_minutes",
    "intent_claim_hours",
    "session_idle_minutes",
    "session_expire_minutes",
    "retention_days",
    "github_repo",
    "github_allow",
    "auto_quiet",
)
"""Project settings exposed as ``--kebab-case`` flags of ``ensemble settings``."""


def register(r: Registry) -> None:
    p = r.add("claim", claim, "claim files or globs")
    p.add_argument("patterns", nargs="+", metavar="PATTERN")
    p.add_argument("--exclusive", action="store_true", help="block others' edits (default: soft)")
    p.add_argument("--reason")
    p.add_argument("--ttl", type=float, metavar="MINUTES")
    p.add_argument("--symbol", help="restrict the claim to one symbol, e.g. Invoice.total")
    p = r.add("release", release, "release claims")
    p.add_argument("patterns", nargs="*", metavar="PATTERN")
    p.add_argument("--id", action="append", metavar="ID")
    p.add_argument("--all-mine", action="store_true", help="release every active claim you hold")

    p = r.add("intent", intent, "declare what you're about to work on")
    p.add_argument("title")
    p.add_argument("--desc")
    p.add_argument("--scope", nargs="+", metavar="GLOB")
    p.add_argument("--symbol", nargs="+", metavar="S")
    p.add_argument("--claim", choices=INTENT_CLAIM_MODES, default="none")
    p = r.add("intent-done", intent_done, "mark an intent done (or --abandon)")
    p.add_argument("id")
    p.add_argument("--note", help="handoff note broadcast to the team")
    p.add_argument("--abandon", action="store_true")

    p = r.add("msg", msg, "message a teammate (or 'all')")
    p.add_argument("to")
    p.add_argument("body", nargs="+")
    p = r.add("decide", decide, "record a team decision")
    p.add_argument("title")
    p.add_argument("--body")
    p.add_argument("--tag", action="append")

    p = r.add("check", check, "check changed files against teammates' claims (exit 1 on block)", json=True)
    p.add_argument("paths", nargs="*")
    p.add_argument("--staged", action="store_true", help="check staged files (pre-commit)")
    p.add_argument("--base", metavar="REF", help="check files changed since REF (CI)")
    p.add_argument("--quiet", "-q", action="store_true", help="only print problems")

    p = r.add("alerts", alerts, "send important team alerts to Slack or Discord (admin)", json=True)
    p.add_argument("channel", nargs="?", choices=("slack", "discord"))
    p.add_argument("url", nargs="?", help="the channel's incoming-webhook URL (kept secret: shown masked)")
    p.add_argument("--min-severity", default="high", choices=("low", "medium", "high", "block"))
    p.add_argument("--off", action="store_true", help="stop sending alerts to this channel")
    p.add_argument("--test", action="store_true", help="send a test message")
    p = r.add("settings", settings, "show or change project settings (admin)", json=True)
    p.add_argument("--policy", choices=POLICIES)
    for name in SETTINGS_FLAGS[1:-3]:
        p.add_argument("--" + name.replace("_", "-"), type=float)
    p.add_argument(
        "--github-repo",
        metavar="OWNER/NAME",
        help="link the GitHub repository the Ensemble App reviews ('' to unlink); several repositories: "
        "owner/a:backend,owner/b:frontend (their names from `ensemble repo`)",
    )
    p.add_argument(
        "--github-allow",
        metavar="WHO",
        help="who may join with `ensemble login`: 'collaborators' (push access to the linked repo) and/or "
        "GitHub logins, comma-separated ('' for join codes only)",
    )
    p.add_argument(
        "--auto-quiet",
        choices=("on", "off"),
        help="stop low and medium warnings of a kind the team keeps rating not useful (default on)",
    )


# --------------------------------------------------------------------------- claims & intents


def _claim_pattern(raw: str, project: Project) -> str:
    """Existing files are resolved from the cwd; globs and not-yet-existing paths are taken as written."""
    return to_repo_path(raw, project) if os.path.exists(raw) else to_repo_pattern(raw, project.root)


def claim(a: argparse.Namespace) -> int:
    project = require_project()
    mode: ClaimMode = "exclusive" if a.exclusive else "soft"
    by_agent = agent_session(project) is not None
    res = as_agent(
        project,
        lambda session_id: project.client.claim(
            session_id=session_id,
            patterns=[_claim_pattern(p, project) for p in a.patterns],
            mode=mode,
            reason=a.reason,
            ttl_minutes=a.ttl,
            symbol=a.symbol,
        ),
    )
    for c in res["claims"]:
        done(f"{c['mode']} claim on {style.bold(c['pattern'])} {style.dim(c['id'])} ({until(c['expires_at'])})")
    for conflict in res["conflicts"]:
        out(f"  {severity(conflict['severity'])} {conflict['message']}")
    if res["claims"] and not by_agent:
        out(
            style.dim(
                "  Teammates' agents see this claim. Your own agents act for you, so it doesn't stop them; "
                "a claim one of your agents takes does stop your other agents."
            )
        )
    return 0


def release(a: argparse.Namespace) -> int:
    project = require_project()
    ids: list[str] = list(a.id or [])
    if a.all_mine:
        me = (project.cfg.member or "").lower()
        ids += [c["id"] for c in project.client.list_claims() if c["member_name"].lower() == me]
    if not ids and not a.patterns:
        if a.all_mine:
            out("You hold no active claims.")
            return 0
        raise CliError("nothing to release: give patterns, --id, or --all-mine")
    body: dict[str, Any] = {}
    if ids:
        body["claim_ids"] = ids
    if a.patterns:
        body["patterns"] = a.patterns
    res = project.client.release(**body)
    done(f"Released {res['released']} claim(s)")
    return 0


def intent(a: argparse.Namespace) -> int:
    project = require_project()
    res = as_agent(
        project,
        lambda session_id: project.client.declare_intent(
            session_id=session_id,
            title=a.title,
            description=a.desc or "",
            scope=a.scope or [],
            symbols=a.symbol or [],
            claim_mode=a.claim,
        ),
    )
    i = res["intent"]
    done(f"Intent {style.bold(i['id'])}: {i['title']}")
    for c in res.get("claims") or []:
        out(f"  claimed {c['pattern']} ({c['mode']})")
    for overlap in [*(res.get("claim_conflicts") or []), *(res.get("overlaps") or [])]:
        out(f"  {severity(overlap['severity'])} {overlap['message']}")
    return 0


def intent_done(a: argparse.Namespace) -> int:
    body: dict[str, Any] = {"status": "abandoned" if a.abandon else "done"}
    if a.note:
        body["handoff_note"] = a.note
    i = require_project().client.update_intent(a.id, **body)["intent"]
    done(f"{i['title']} → {i['status']}")
    return 0


# --------------------------------------------------------------------------- messages & decisions


def msg(a: argparse.Namespace) -> int:
    project = require_project()
    res = as_agent(
        project, lambda session_id: project.client.send_message(a.to, " ".join(a.body), session_id=session_id)
    )
    done(f"Sent to {res['notifications']} member(s)")
    return 0


def decide(a: argparse.Namespace) -> int:
    d = require_project().client.record_decision(a.title, a.body or "", a.tag or [])
    done(f"Decision {style.dim(d['id'])}: {d['title']}")
    return 0


# --------------------------------------------------------------------------- check (pre-commit / CI)


def _git(root: str, *args: str) -> str | None:
    return git.run(*args, cwd=root, timeout=GIT_TIMEOUT)


def changed_files(root: str, *, staged: bool, base: str | None) -> list[str]:
    """Repo-relative files changed against *base*, in the index (*staged*), or in the work tree."""
    if _git(root, "rev-parse", "--git-dir") is None:
        raise CliError("not a git repository: pass the paths to check explicitly")
    if base:
        diff = _git(root, "diff", "--name-only", f"{base}...HEAD")
        if diff is None:
            raise CliError(f"cannot diff against {base!r}")
        listings: list[str | None] = [diff]
    elif staged:
        listings = [_git(root, "diff", "--name-only", "--cached")]
    else:
        tracked = _git(root, "diff", "--name-only", "HEAD")
        if tracked is None:  # no commits yet
            tracked = _git(root, "diff", "--name-only", "--cached")
        listings = [tracked, _git(root, "ls-files", "--others", "--exclude-standard")]
    files = (normalize_path(line) for listing in listings for line in (listing or "").splitlines())
    return list(dict.fromkeys(f for f in files if f))


def check(a: argparse.Namespace) -> int:
    project = require_project()
    if a.paths:
        paths = [to_repo_path(p, project) for p in a.paths]
    else:
        paths = changed_files(project.root, staged=a.staged, base=a.base)
    results: dict[str, Any] = {}

    def look(session_id: str | None) -> None:
        for start in range(0, len(paths), CHECK_BATCH_SIZE):
            batch = paths[start : start + CHECK_BATCH_SIZE]
            results.update(project.client.check_batch(batch, session_id=session_id)["results"])

    # a commit or CI gate is the member's, whoever runs it; an agent looking ahead asks for its own session
    look(None) if a.staged or a.base else as_agent(project, look)
    denied = [path for path, r in results.items() if r["decision"] == "deny"]
    if a.json:
        dump_json({"results": results, "denied": denied})
        return 1 if denied else 0
    if not results:
        out(style.dim("No changed files to check."))
    for path, r in results.items():
        if r["decision"] == "allow":
            if not a.quiet:
                out(f"{style.green(OK)} {path}")
            continue
        out(style.red(f"{BAD} {path} (blocked)") if r["decision"] == "deny" else style.yellow(f"! {path}"))
        for conflict in r["conflicts"]:
            out(f"    {severity(conflict['severity'])} {conflict['message']}")
    if denied:
        err(style.red(f"{len(denied)} file(s) touch teammates' exclusive claims."))
        return 1
    return 0


# --------------------------------------------------------------------------- settings


def alerts(a: argparse.Namespace) -> int:
    client = require_project().client
    if a.channel and a.off:
        removed = client.remove_alert(a.channel)["removed"]
        done(f"Removed {a.channel} alerts" if removed else f"No {a.channel} alerts were set up")
        return 0
    if a.channel and a.url:
        client.set_alert(a.channel, a.url, a.min_severity)
        done(f"Alerts at {a.min_severity} severity and above now go to {a.channel}")
    if a.channel and (a.test or a.url):
        client.test_alert(a.channel)
        done(f"Sent a test message to {a.channel}")
    items = client.alerts()
    if a.json:
        dump_json(items)
        return 0
    if not items:
        out(style.dim("No alert channels. Add one: ensemble alerts slack https://hooks.slack.com/services/…"))
    for item in items:
        out(f"  {item['channel']:<8} {item['url']}  (≥ {item['min_severity']})")
    return 0


def settings(a: argparse.Namespace) -> int:
    client = require_project().client
    changes: dict[str, object] = {name: value for name in SETTINGS_FLAGS if (value := getattr(a, name)) is not None}
    if "auto_quiet" in changes:
        changes["auto_quiet"] = changes["auto_quiet"] == "on"
    project = client.update_settings(**changes) if changes else client.me()["project"]
    if a.json:
        dump_json(project["settings"])
        return 0
    if changes:
        done(f"Updated {', '.join(sorted(changes))}")
    for key, value in sorted(project["settings"].items()):
        out(f"  {key:<28} {style.bold(str(value))}")
    return 0
