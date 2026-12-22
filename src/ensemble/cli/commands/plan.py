"""``ensemble plan "<task>"``: split a task into parts with no shared files, and hand them out.

The plan is kept in the clone's git folder (never committed) so it can be read, edited and then sent
with ``ensemble plan --send``. Sending records the plan as a team decision, messages each teammate
their part (their agent sees it on its next prompt), and declares your own part as your intent.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from typing import Any, cast

from ... import planning
from ...client import Client
from ..context import CliError, Project, require_project
from ..output import done, dump_json, err, out, style
from . import Registry

PLAN_FILE = "ensemble-plan.json"


def register(r: Registry) -> None:
    p = r.add(
        "plan", plan, "split a task into parts teammates can do at once without touching the same files", json=True
    )
    p.add_argument("task", nargs="*", help="the task, in words (omit with --send to send the last plan)")
    p.add_argument("--to", metavar="NAMES", help="comma-separated members to assign parts to (you included: your name)")
    p.add_argument("--parts", type=int, default=planning.MAX_PARTS, help=f"most parts (default {planning.MAX_PARTS})")
    p.add_argument(
        "--send", action="store_true", help="record the plan, message each part to its member, declare yours"
    )
    p.add_argument("--via", choices=("auto", "api", "claude-code"), default="auto", help="which model access to use")


def plan(a: argparse.Namespace) -> int:
    project = require_project()
    me = str(project.client.me()["member"]["name"])
    path = _plan_path(project.root)
    task = " ".join(a.task).strip()
    if task:
        result = _make(project, task, me, a)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2)
    elif a.send:
        result = _load(path)
    else:
        raise CliError('say what to plan: ensemble plan "add CSV export to reports" --to alice,bob')
    sent = _send(project.client, result, me) if a.send else None
    if a.json:
        dump_json({"plan": result, "saved": path, "sent": sent})
        return 0
    _show(result)
    if sent is None:
        out(style.dim(f"\nSaved to {path} (edit it if you like). Send it: ensemble plan --send"))
    else:
        for line in sent:
            out(f"  {line}")
        done("Plan recorded as a team decision.")
    return 0


def _make(project: Project, task: str, me: str, a: argparse.Namespace) -> planning.Plan:
    members = [m.strip() for m in (a.to or "").split(",") if m.strip()]
    known = {str(m["name"]) for m in project.client.status().get("members") or [] if not m.get("revoked_at")}
    unknown = [m for m in members if m not in known]
    if unknown:
        raise CliError(f"not members of this project: {', '.join(unknown)} (see: ensemble who)")
    ask = planning.choose_asker(a.via)
    if ask is None:
        raise CliError(
            "planning needs Claude: set ANTHROPIC_API_KEY (or run `ant auth login`) with "
            "pip install 'ensemble-agents[semantic]', or install Claude Code (`claude` on PATH)"
        )
    err(style.dim("Planning (this takes a minute)…"))
    status = project.client.status()
    parts = max(1, min(a.parts, 20))
    result = planning.make_plan(ask, task, project.root, status, me, members, parts, project.client.prefix)
    if result is None:
        raise CliError("the model gave no usable plan; try again, or describe the task in more detail")
    return result


def _send(client: Client, result: planning.Plan, me: str) -> list[str]:
    lines: list[str] = []
    for part in result["parts"]:
        if part["member"] == me:
            res = client.declare_intent(title=part["title"], description=part["description"], scope=part["files"])
            lines.append(f"part {part['number']}: declared as your intent {res['intent']['id']}")
        elif part["member"]:
            client.send_message(part["member"], planning.message_for(result, part, me))
            lines.append(f"part {part['number']}: sent to {part['member']}")
        else:
            lines.append(f"part {part['number']}: unassigned")
    client.record_decision(f"Plan: {result['task'][:480]}", planning.summary(result), tags=["plan"])
    return lines


def _show(result: planning.Plan) -> None:
    out(style.bold(f"Plan: {result['task']}"))
    for part in result["parts"]:
        who = part["member"] or style.dim("unassigned")
        after = style.dim(f"  after {', '.join(map(str, part['depends_on']))}") if part["depends_on"] else ""
        out(f"\n{style.bold(str(part['number']) + '.')} {part['title']}  [{who}]{after}")
        if part["description"]:
            for line in part["description"].splitlines():
                out(f"   {line}")
        if part["files"]:
            out(style.dim("   files: " + ", ".join(part["files"])))
    if result["notes"]:
        out(f"\n{result['notes']}")
    for problem in result["problems"]:
        out(style.yellow(f"! {problem}"))


def _plan_path(root: str) -> str:
    """In this worktree's git folder, where it is never committed; outside git, the project root."""
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--absolute-git-dir"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        res = None
    folder = res.stdout.strip() if res is not None and res.returncode == 0 and res.stdout.strip() else root
    return os.path.join(folder, PLAN_FILE)


def _load(path: str) -> planning.Plan:
    try:
        with open(path, encoding="utf-8") as handle:
            data: Any = json.load(handle)
    except FileNotFoundError:
        raise CliError('no plan to send yet: ensemble plan "<task>" --to alice,bob') from None
    except ValueError as error:
        raise CliError(f"{path} is not valid JSON ({error}); fix it or plan again") from None
    if not isinstance(data, dict) or not isinstance(data.get("parts"), list) or not data.get("task"):
        raise CliError(f"{path} is not a plan; plan again")
    members = sorted({str(p.get("member") or "") for p in data["parts"] if isinstance(p, dict)} - {""})
    checked = planning.parse(data, str(data["task"]), members, 50)
    checked["problems"] = cast("list[str]", data.get("problems") or [])
    return checked
