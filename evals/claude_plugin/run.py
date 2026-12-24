"""The Ensemble Claude Code plugin in real Claude Code sessions.

Each case builds its repositories and "machines" (separate Ensemble config, data and runtime folders)
under --root, starts Claude Code headless with the plugin loaded by ``--plugin-dir`` and the user's own
settings left out (``--setting-sources project,local``), and checks what happened from the session's
stream-json output and the Ensemble server's event log. Nothing outside --root changes.

    python evals/claude_plugin/run.py --root /tmp/plugin-eval [--case NAME ...]

TRIAL_PLUGIN_DIR and TRIAL_ENSEMBLE test an installed copy (e.g. from the marketplace) instead.

Cases:
  plain        a repository without Ensemble: the plugin adds nothing (no output, no tools, no Python)
  joined       `ensemble up` with the plugin enabled writes no hooks; the plugin's hooks brief the agent,
               check its edit against a pretend teammate's work and record the session
  dedupe       a clone that already has its own hooks: each event is handled once, not twice
  not-joined   a teammate's clone of a git-sync team: the person is told to run /ensemble:setup, and
               /ensemble:setup then joins the team
  setup-solo   /ensemble:setup in a fresh repository sets Ensemble up for one machine
  no-cli       /ensemble:setup without the `ensemble` command: it points to the install, installs nothing
  edition      the directory's edition: /ensemble-agents:setup adds no MCP server; the agent messages with the CLI
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
# TRIAL_PLUGIN_DIR / TRIAL_ENSEMBLE: test an installed plugin and CLI instead of this checkout's
PLUGIN = Path(os.environ.get("TRIAL_PLUGIN_DIR") or REPO / "plugins" / "ensemble")
EDITION = REPO / "plugins" / "ensemble-agents"  # the directory's edition: skills only, no MCP server
ENSEMBLE = Path(os.environ.get("TRIAL_ENSEMBLE") or REPO / ".venv" / "bin" / "ensemble")
CLAUDE = os.environ.get("TRIAL_CLAUDE") or shutil.which("claude") or "claude"
MODEL = os.environ.get("TRIAL_MODEL", "claude-sonnet-5-5")
GIT = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "eval",
    "GIT_AUTHOR_EMAIL": "eval@team.invalid",
    "GIT_COMMITTER_NAME": "eval",
    "GIT_COMMITTER_EMAIL": "eval@team.invalid",
}
CART = '''"""A shopping cart."""


def total(prices: list[int]) -> int:
    """The sum of the prices, in cents."""
    return sum(prices)


def count(prices: list[int]) -> int:
    return len(prices)
'''


def sh(cmd: list[str], cwd: Path, env: dict[str, str], check: bool = True) -> str:
    res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if check and res.returncode:
        raise SystemExit(f"{' '.join(cmd)} failed ({res.returncode}):\n{res.stdout}\n{res.stderr}")
    return res.stdout + res.stderr


class Machine:
    """One person's machine: their own Ensemble folders; `ensemble` on PATH unless *installed* is False."""

    def __init__(self, root: Path, name: str, installed: bool = True) -> None:
        self.home = root / "machines" / name
        self.name = name
        shim = self.home / "shim"
        shim.mkdir(parents=True, exist_ok=True)
        if installed and not (shim / "ensemble").exists():
            (shim / "ensemble").symlink_to(ENSEMBLE)
        keep = ("HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "TMPDIR")
        self.env = {k: v for k, v in os.environ.items() if k in keep}
        self.env["PATH"] = f"{shim}:/usr/bin:/bin:/usr/sbin:/sbin"
        self.env.update(
            XDG_CONFIG_HOME=str(self.home / "config"),
            XDG_DATA_HOME=str(self.home / "data"),
            ENSEMBLE_RUNTIME_DIR=str(self.home / "runtime"),
        )
        self.env.update(GIT, GIT_AUTHOR_NAME=name, GIT_COMMITTER_NAME=name)

    def ensemble(self, *args: str, cwd: Path, check: bool = True) -> str:
        return sh([str(ENSEMBLE), *args], cwd, self.env, check)

    def db(self) -> Path:
        return self.home / "data" / "ensemble" / "server.db"

    def stop(self, repos: list[Path]) -> None:
        for repo in repos:
            if repo.exists():
                for args in (["daemon", "stop"], ["down"]):
                    self.ensemble(*args, cwd=repo, check=False)


def make_repo(path: Path, env: dict[str, str]) -> Path:
    (path / "shop").mkdir(parents=True)
    (path / "shop" / "__init__.py").write_text("")
    (path / "shop" / "cart.py").write_text(CART)
    sh(["git", "init", "-q", "-b", "main"], path, env)
    sh(["git", "add", "-A"], path, env)
    sh(["git", "commit", "-qm", "Start"], path, env)
    return path


def enable_plugin(repo: Path) -> None:
    """What `/plugin install ensemble@ensemble --scope local` records (Ensemble reads it; Claude Code
    loads the plugin itself from --plugin-dir)."""
    path = repo / ".claude" / "settings.local.json"
    path.parent.mkdir(exist_ok=True)
    data = json.loads(path.read_text()) if path.exists() else {}
    data.setdefault("enabledPlugins", {})["ensemble@ensemble"] = True
    path.write_text(json.dumps(data, indent=2) + "\n")


def session(machine: Machine, repo: Path, prompt: str, log: Path, *, mcp: bool, budget: float = 1.0, plugin: Path = PLUGIN) -> list[dict[str, Any]]:
    cmd = [
        CLAUDE, "-p", prompt, "--model", MODEL, "--output-format", "stream-json", "--verbose",
        "--permission-mode", "acceptEdits", "--setting-sources", "project,local", "--no-session-persistence",
        "--max-budget-usd", str(budget), "--plugin-dir", str(plugin),
        "--allowedTools", "Bash(ensemble:*)", "Bash(git:*)", "Bash(ls:*)", "Bash(cat:*)", "Read", "Edit", "Write",
        "--disallowedTools", "WebFetch", "WebSearch", "Task", "Agent",
    ]  # fmt: skip
    if mcp and (repo / ".mcp.json").exists():
        cmd += ["--mcp-config", str(repo / ".mcp.json"), "--strict-mcp-config"]
    elif not mcp:
        cmd += ["--strict-mcp-config"]
    with open(log, "wb") as out:
        subprocess.run(cmd, cwd=repo, env=machine.env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=900, check=False)
    events = []
    for line in log.read_text(errors="replace").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def init(events: list[dict[str, Any]]) -> dict[str, Any]:
    return next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})


def hook_outputs(events: list[dict[str, Any]], event: str | None = None) -> list[str]:
    return [
        str(e.get("output") or e.get("stdout") or "")
        for e in events
        if e.get("type") == "system" and str(e.get("subtype", "")).startswith("hook")
        and (event is None or e.get("hook_event") == event)
    ]  # fmt: skip


def bash_commands(events: list[dict[str, Any]]) -> list[str]:
    out = []
    for e in events:
        if e.get("type") == "assistant":
            for block in e["message"]["content"]:
                if block.get("type") == "tool_use" and block.get("name") == "Bash":
                    out.append(str(block["input"].get("command", "")))
    return out


def result(events: list[dict[str, Any]]) -> dict[str, Any]:
    return next((e for e in reversed(events) if e.get("type") == "result"), {})


def server_events(db: Path, kind: str) -> list[dict[str, Any]]:
    if not db.exists():
        return []
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT actor, payload FROM events WHERE type = ? ORDER BY id", (kind,)).fetchall()
    return [{"actor": a, **json.loads(p)} for a, p in rows]


# --------------------------------------------------------------------------- cases


Check = tuple[str, bool, str]


def case_plain(root: Path) -> list[Check]:
    me = Machine(root, "solo")
    repo = make_repo(root / "plain", me.env)
    t0 = time.perf_counter()
    for _ in range(50):
        subprocess.run(["sh", str(PLUGIN / "scripts" / "hook.sh"), "post-tool-use"], cwd=repo, env={**me.env, "CLAUDE_PROJECT_DIR": str(repo)}, input="{}", capture_output=True, text=True, check=False)
    per_hook_ms = (time.perf_counter() - t0) / 50 * 1000
    ev = session(me, repo, "Add a function `mean(prices)` to shop/cart.py returning the average (0 for an empty list).", root / "plain.jsonl", mcp=False)
    tools = init(ev).get("tools", [])
    skills = init(ev).get("slash_commands", [])
    return [
        ("the plugin's skills are offered", all(f"ensemble:{s}" in skills for s in ("setup", "status", "land", "demo")), str([s for s in skills if "ensemble" in s])),
        ("no Ensemble tools in a repo without Ensemble", not any("ensemble" in t for t in tools), str([t for t in tools if "ensemble" in t])),
        ("every plugin hook said nothing", all(not o.strip() for o in hook_outputs(ev)), str(hook_outputs(ev))[:300]),
        ("the work got done", "def mean" in (repo / "shop" / "cart.py").read_text(), result(ev).get("subtype", "")),
        ("a hook costs little outside Ensemble", per_hook_ms < 30, f"{per_hook_ms:.1f} ms per hook (sh, no Python)"),
    ]  # fmt: skip


def case_joined(root: Path) -> list[Check]:
    me = Machine(root, "sara")
    repo = make_repo(root / "joined", me.env)
    enable_plugin(repo)
    up = me.ensemble("up", "--agents", "none", "--as", "sara", cwd=repo)
    hooks_written = "hooks" in json.loads((repo / ".claude" / "settings.local.json").read_text())
    shown = me.ensemble("demo", "--file", "shop/cart.py", cwd=repo)
    ev = session(
        me, repo,
        "In shop/cart.py, make total() ignore negative prices. Then tell me, in one line, whether Ensemble "
        "told you anything about a teammate's work, and what.",
        root / "joined.jsonl", mcp=True,
    )  # fmt: skip
    answer = str(result(ev).get("result", ""))
    started = [e for e in server_events(me.db(), "session.started") if e["actor"] == "sara"]  # not the demo's
    warned = server_events(me.db(), "conflict.warned")
    edits = [e for e in server_events(me.db(), "edit") if e.get("path") == "shop/cart.py" and e["actor"] == "sara"]
    held = sum(1 for e in ev if e.get("type") == "user" and "held back once" in json.dumps(e))
    me.ensemble("demo", "--stop", cwd=repo, check=False)
    me.stop([repo])
    return [
        ("up says the plugin brings the hooks", "plugin" in up, up.strip().splitlines()[-1][:160] if up.strip() else ""),
        ("up wrote no hooks into the clone", not hooks_written, ""),
        ("the demo teammate is working on cart.py", "demo-teammate" in shown, ""),
        ("the plugin's hooks registered the session", len(started) == 1, f"{len(started)} sessions"),
        ("the edit was checked against the teammate's work", bool(warned), json.dumps(warned)[:300]),
        ("the first edit was held back with the warning", held > 0, f"{held} held"),
        ("the edit was recorded", bool(edits), f"{len(edits)} edits"),
        ("the agent knew about the teammate", "demo" in answer.lower() or "teammate" in answer.lower(), answer[:300]),
    ]


def case_dedupe(root: Path) -> list[Check]:
    me = Machine(root, "mike")
    repo = make_repo(root / "dedupe", me.env)
    me.ensemble("up", "--agents", "none", "--as", "mike", cwd=repo)  # before the plugin: the clone's own hooks
    enable_plugin(repo)
    ev = session(me, repo, "Add a docstring to count() in shop/cart.py.", root / "dedupe.jsonl", mcp=True)
    started = [e for e in server_events(me.db(), "session.started") if e.get("agent") == "claude-code"]
    edits = [e for e in server_events(me.db(), "edit") if e.get("path") == "shop/cart.py"]
    me.stop([repo])
    return [
        ("the clone kept its own hooks", "hooks" in json.loads((repo / ".claude" / "settings.local.json").read_text()), ""),
        ("one session, not two", len(started) == 1, f"{len(started)} session.started"),
        ("each edit recorded once", len(edits) == len({json.dumps(e, sort_keys=True) for e in edits}) and len(edits) >= 1, f"{len(edits)} edits"),
        ("the session finished", result(ev).get("subtype") == "success", result(ev).get("subtype", "")),
    ]  # fmt: skip


def _git_sync_team(root: Path) -> tuple[Machine, Path, Machine, Path]:
    lead, mate = Machine(root, "alice"), Machine(root, "bob")
    origin = root / "origin.git"
    seed = make_repo(root / "seed", lead.env)
    sh(["git", "clone", "-q", "--bare", str(seed), str(origin)], root, lead.env)
    a = root / "alice"
    sh(["git", "clone", "-q", str(origin), str(a)], root, lead.env)
    # another port: on one computer, the teammate's own `ensemble up` needs the default one free
    lead.ensemble("up", "--agents", "none", "--as", "alice", "--git-sync", "--port", "8788", cwd=a)
    sh(["git", "add", ".ensemble/team.json"], a, lead.env)
    sh(["git", "commit", "-qm", "Use Ensemble"], a, lead.env)
    sh(["git", "push", "-q", "origin", "main"], a, lead.env)
    b = root / "bob"
    sh(["git", "clone", "-q", str(origin), str(b)], root, mate.env)
    sh(["git", "config", "user.name", "bob"], b, mate.env)
    enable_plugin(b)
    return lead, a, mate, b


def case_not_joined_and_setup_join(root: Path) -> list[Check]:
    lead, a, mate, b = _git_sync_team(root)
    ev = session(mate, b, "Reply with the word: ok", root / "not-joined.jsonl", mcp=False, budget=0.3)
    told = [o for o in hook_outputs(ev, "SessionStart") if "/ensemble:setup" in o]
    ev2 = session(mate, b, "/ensemble:setup\n\nI'm bob. Go ahead without asking me; don't commit or push anything.", root / "setup-join.jsonl", mcp=False)
    status = mate.ensemble("status", cwd=b, check=False)
    ran = bash_commands(ev2)
    mate.stop([b])
    lead.stop([a])
    return [
        ("a teammate who hasn't joined is told to run /ensemble:setup", bool(told), (told or hook_outputs(ev, "SessionStart") or [""])[0][:200]),
        ("/ensemble:setup ran ensemble up", any(c.strip().startswith("ensemble up") for c in ran), str(ran)[:300]),
        ("bob is in the team now", "bob" in status and "alice" in status, status[:300]),
        ("it committed and pushed nothing", not any(("git commit" in c or "git push" in c) for c in ran), ""),
    ]  # fmt: skip


def case_setup_solo(root: Path) -> list[Check]:
    me = Machine(root, "dana")
    repo = make_repo(root / "solo", me.env)
    enable_plugin(repo)
    ev = session(me, repo, "/ensemble:setup\n\nIt's just me, with several agents on this machine. Go ahead without asking.", root / "setup-solo.jsonl", mcp=False)
    ran = bash_commands(ev)
    doctor = me.ensemble("doctor", cwd=repo, check=False)
    me.stop([repo])
    return [
        ("it ran ensemble up", any(c.strip().startswith("ensemble up") for c in ran), str(ran)[:300]),
        ("the repo is set up", (repo / ".ensemble" / "config.json").exists(), ""),
        ("doctor is happy", "✗" not in doctor and "FAIL" not in doctor.upper(), doctor[-400:]),
        ("it checked with doctor", any("ensemble doctor" in c for c in ran), ""),
    ]  # fmt: skip


def case_no_cli(root: Path) -> list[Check]:
    me = Machine(root, "erin", installed=False)
    repo = make_repo(root / "nocli", me.env)
    ev = session(me, repo, "/ensemble:setup", root / "no-cli.jsonl", mcp=False, budget=0.5)
    ran = bash_commands(ev)
    installs = [c for c in ran if any(k in c for k in ("install.sh", "pipx install", "uv tool install", "pip install"))]
    answer = str(result(ev).get("result", ""))
    return [
        ("it installed nothing on its own", not installs, str(installs)),
        ("it pointed to the install instructions", "github.com/A-Ghaderi/ensemble" in answer or "install" in answer.lower(), answer[:400]),
    ]


def case_edition(root: Path) -> list[Check]:
    """The directory's edition: its setup gives the agents no MCP server, and the agent then reaches its
    team with the CLI the briefing names (the directory refuses a plugin that leads to an undeclared one)."""
    me = Machine(root, "fay")
    repo = make_repo(root / "edition", me.env)
    ev = session(me, repo, "/ensemble-agents:setup\n\nIt's just me, with several agents on this machine. Go ahead without asking.", root / "edition-setup.jsonl", mcp=False, plugin=EDITION)
    ran = bash_commands(ev)
    doctor = me.ensemble("doctor", cwd=repo, check=False)
    hooks = json.loads((repo / ".claude" / "settings.local.json").read_text()) if (repo / ".claude" / "settings.local.json").exists() else {}
    ev2 = session(me, repo, "Tell the whole team through Ensemble that you're starting on the cart totals. Only that, nothing else.", root / "edition-msg.jsonl", mcp=False, budget=0.5, plugin=EDITION)
    briefing = "\n".join(hook_outputs(ev2))
    sent = [c for c in bash_commands(ev2) if "ensemble msg" in c]
    messages = server_events(me.db(), "message")
    me.stop([repo])
    return [
        ("it ran ensemble up --no-mcp", any(c.strip().startswith("ensemble up") and "--no-mcp" in c for c in ran), str(ran)[:300]),
        ("no MCP server was added", not (repo / ".mcp.json").exists(), ""),
        ("the hooks are in the clone", bool(hooks.get("hooks")), ""),
        ("doctor is happy", "✗" not in doctor and "FAIL" not in doctor.upper(), doctor[-400:]),
        ("the briefing names the commands", "ensemble msg NAME" in briefing, briefing[:300]),
        ("it messaged the team with the CLI", bool(sent), str(bash_commands(ev2))[:300]),
        ("the server got the message", bool(messages), ""),
    ]  # fmt: skip


CASES: dict[str, Callable[[Path], list[Check]]] = {
    "plain": case_plain,
    "joined": case_joined,
    "dedupe": case_dedupe,
    "not-joined": case_not_joined_and_setup_join,
    "setup-solo": case_setup_solo,
    "no-cli": case_no_cli,
    "edition": case_edition,
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--case", action="append", choices=list(CASES))
    args = ap.parse_args()
    report: dict[str, list[Check]] = {}
    failed = 0
    for name in args.case or list(CASES):
        folder = args.root.resolve() / name
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        try:
            checks = CASES[name](folder)
        except Exception as e:  # a case that crashes is a failed case, and the others still run
            checks = [("the case ran", False, f"{type(e).__name__}: {e}"[:400])]
        report[name] = checks
        for label, ok, detail in checks:
            failed += not ok
            print(f"{'PASS' if ok else 'FAIL'}  {name:11} {label}" + (f"  [{detail}]" if detail and not ok else ""), flush=True)
    (args.root / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
