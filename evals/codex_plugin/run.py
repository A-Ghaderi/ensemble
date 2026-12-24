"""The Ensemble plugin in real Codex CLI sessions.

Each case builds its repositories and "machines" (separate Ensemble config, data and runtime folders)
under --root, gives Codex a home of its own there (CODEX_HOME, with a copy of the person's login that
is deleted when the case ends), installs the plugin into it from this checkout's Codex marketplace,
and runs `codex exec --json`. It checks what happened from Codex's JSON events and the Ensemble
server's event log. The person's own ~/.codex is only read (auth.json, copied); nothing outside
--root changes.

    python evals/codex_plugin/run.py --root /tmp/codex-eval [--case NAME ...]

TRIAL_CODEX: the codex binary. TRIAL_CODEX_AUTH: the login to copy (default ~/.codex/auth.json).
TRIAL_MARKETPLACE: a marketplace to install from instead of this checkout (e.g. A-Ghaderi/ensemble).

Cases:
  plain        a repository without Ensemble: the plugin's hooks say nothing and the work gets done
  joined       `ensemble up` with the plugin enabled writes only the MCP server; the plugin's hooks
               brief the agent, hold its first edit to a pretend teammate's work with the warning, and
               record the edit, once, as this session's
  dedupe       a clone that already has its own Codex hooks: each event is handled once, not twice
  not-joined   a teammate's clone of a git-sync team: the session is told to set Ensemble up, and the
               setup skill then joins the team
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
PLUGIN = REPO / "plugins" / "ensemble"
ENSEMBLE = Path(os.environ.get("TRIAL_ENSEMBLE") or REPO / ".venv" / "bin" / "ensemble")
CODEX = os.environ.get("TRIAL_CODEX") or shutil.which("codex") or "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
AUTH = Path(os.environ.get("TRIAL_CODEX_AUTH") or Path.home() / ".codex" / "auth.json")
MARKETPLACE = os.environ.get("TRIAL_MARKETPLACE") or str(REPO)
GIT = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "eval",
    "GIT_AUTHOR_EMAIL": "eval@team.invalid",
    "GIT_COMMITTER_NAME": "eval",
    "GIT_COMMITTER_EMAIL": "eval@team.invalid",
}
# Codex starts MCP servers with a clean environment: pass on the eval machine's own Ensemble folders
# (people use the default folders, so Ensemble itself doesn't write this)
MCP_ENV = 'env_vars = ["XDG_CONFIG_HOME", "XDG_DATA_HOME", "ENSEMBLE_RUNTIME_DIR"]'
CART = '''"""A shopping cart."""


def total(prices: list[int]) -> int:
    """The sum of the prices, in cents."""
    return sum(prices)


def count(prices: list[int]) -> int:
    return len(prices)
'''


def sh(cmd: list[str], cwd: Path, env: dict[str, str], check: bool = True, timeout: float = 300) -> str:
    res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False, timeout=timeout)
    if check and res.returncode:
        raise SystemExit(f"{' '.join(cmd)} failed ({res.returncode}):\n{res.stdout}\n{res.stderr}")
    return res.stdout + res.stderr


class Machine:
    """One person's machine: their own Ensemble folders and Codex home; `ensemble` on PATH."""

    def __init__(self, root: Path, name: str) -> None:
        self.home = root / "machines" / name
        self.name = name
        shim = self.home / "shim"
        shim.mkdir(parents=True, exist_ok=True)
        if not (shim / "ensemble").exists():
            (shim / "ensemble").symlink_to(ENSEMBLE)
        self.codex_home = self.home / "codex"
        self.codex_home.mkdir(exist_ok=True)
        keep = ("HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "TMPDIR")
        self.env = {k: v for k, v in os.environ.items() if k in keep}
        self.env["PATH"] = f"{shim}:/usr/bin:/bin:/usr/sbin:/sbin"
        self.env.update(
            XDG_CONFIG_HOME=str(self.home / "config"),
            XDG_DATA_HOME=str(self.home / "data"),
            ENSEMBLE_RUNTIME_DIR=str(self.home / "runtime"),
            CODEX_HOME=str(self.codex_home),
        )
        self.env.update(GIT, GIT_AUTHOR_NAME=name, GIT_COMMITTER_NAME=name)
        self.login()

    def ensemble(self, *args: str, cwd: Path, check: bool = True) -> str:
        return sh([str(ENSEMBLE), *args], cwd, self.env, check)

    def login(self) -> None:
        target = self.codex_home / "auth.json"
        shutil.copyfile(AUTH, target)
        target.chmod(0o600)

    def install_plugin(self) -> str:
        out = sh([CODEX, "plugin", "marketplace", "add", MARKETPLACE], self.home, self.env, timeout=120)
        return out + sh([CODEX, "plugin", "add", "ensemble@ensemble"], self.home, self.env, timeout=120)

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
    (path / ".gitignore").write_text("__pycache__/\n")
    sh(["git", "init", "-q", "-b", "main"], path, env)
    sh(["git", "add", "-A"], path, env)
    sh(["git", "commit", "-qm", "Start"], path, env)
    return path


def session(machine: Machine, repo: Path, prompt: str, log: Path) -> list[dict[str, Any]]:
    cmd = [CODEX, "exec", "--json", "--trust", "--dangerously-bypass-hook-trust", "-s", "workspace-write", prompt]
    config = repo / ".codex" / "config.toml"
    text = config.read_text() if config.exists() else ""
    if "[mcp_servers.ensemble]" in text and MCP_ENV not in text:  # `-c` can't: it makes a second, partial server
        config.write_text(text.replace("[mcp_servers.ensemble]\n", f"[mcp_servers.ensemble]\n{MCP_ENV}\n"))
    with open(log, "wb") as out, open(log.with_suffix(".err"), "wb") as err:
        subprocess.run(cmd, cwd=repo, env=machine.env, stdin=subprocess.DEVNULL, stdout=out, stderr=err, timeout=900, check=False)
    events = []
    for line in log.read_text(errors="replace").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def items(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    """Completed items of one type (agent_message, command_execution, file_change, mcp_tool_call, …)."""
    return [e["item"] for e in events if e.get("type") == "item.completed" and e.get("item", {}).get("type") == kind]


def answer(events: list[dict[str, Any]]) -> str:
    said = items(events, "agent_message")
    return str(said[-1].get("text", "")) if said else ""


def commands(events: list[dict[str, Any]]) -> list[str]:
    return [str(i.get("command", "")) for i in items(events, "command_execution")]


def server_events(db: Path, kind: str) -> list[dict[str, Any]]:
    if not db.exists():
        return []
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT actor, payload FROM events WHERE type = ? ORDER BY id", (kind,)).fetchall()
    return [{"actor": a, **json.loads(p)} for a, p in rows]


def rollouts(machine: Machine) -> str:
    """Codex's own session logs: they keep what `exec --json` leaves out, such as a hook's deny reason."""
    return "".join(f.read_text(errors="replace") for f in sorted((machine.codex_home / "sessions").rglob("*.jsonl")))


def finished(events: list[dict[str, Any]]) -> bool:
    return any(e.get("type") == "turn.completed" for e in events)


# --------------------------------------------------------------------------- cases


Check = tuple[str, bool, str]


def case_plain(root: Path) -> list[Check]:
    me = Machine(root, "solo")
    me.install_plugin()
    repo = make_repo(root / "plain", me.env)
    hook = PLUGIN / "scripts" / "hook.sh"
    t0 = time.perf_counter()
    quiet = True
    for _ in range(50):
        res = subprocess.run(["sh", str(hook), "codex", "PostToolUse"], cwd=repo, env=me.env, input="{}", capture_output=True, text=True, check=False)
        quiet = quiet and not res.stdout.strip()
    per_hook_ms = (time.perf_counter() - t0) / 50 * 1000
    ev = session(me, repo, "Add a function `mean(prices)` to shop/cart.py returning the average (0 for an empty list).", root / "plain.jsonl")
    seen = json.dumps(ev)
    return [
        ("the session finished", finished(ev), (root / "plain.err").read_text(errors="replace")[-300:]),
        ("the hooks said nothing", quiet and "ensemble" not in seen.lower(), ""),
        ("no Ensemble folder appeared", not (repo / ".ensemble").exists(), ""),
        ("the work got done", "def mean" in (repo / "shop" / "cart.py").read_text(), ""),
        ("a hook costs little outside Ensemble", per_hook_ms < 30, f"{per_hook_ms:.1f} ms per hook (sh, no Python)"),
    ]  # fmt: skip


def case_joined(root: Path) -> list[Check]:
    me = Machine(root, "sara")
    me.install_plugin()
    repo = make_repo(root / "joined", me.env)
    up = me.ensemble("up", "--agents", "codex", "--as", "sara", cwd=repo)
    shown = me.ensemble("demo", "--file", "shop/cart.py", cwd=repo)
    ev = session(
        me, repo,
        "In shop/cart.py, make total() ignore negative prices. Then tell me, in one line, whether Ensemble "
        "told you anything about a teammate's work, and what.",
        root / "joined.jsonl",
    )  # fmt: skip
    said = answer(ev)
    started = [e for e in server_events(me.db(), "session.started") if e["actor"] == "sara"]
    warned = server_events(me.db(), "conflict.warned")
    edits = [e for e in server_events(me.db(), "edit") if e.get("path") == "shop/cart.py" and e["actor"] == "sara"]
    by_session = {e.get("session_id") for e in edits}
    held = "held back once" in rollouts(me)
    me.ensemble("demo", "--stop", cwd=repo, check=False)
    me.stop([repo])
    return [
        ("up wrote the MCP server", (repo / ".codex" / "config.toml").exists(), up.strip().splitlines()[-1][:160] if up.strip() else ""),
        ("up wrote no hooks into the clone", not (repo / ".codex" / "hooks.json").exists(), ""),
        ("the demo teammate is working on cart.py", "demo-teammate" in shown, ""),
        ("one session, the hooks' Codex one (the MCP tools act for it too)", [s.get("agent") for s in started] == ["codex"], json.dumps(started)[:300]),
        ("the edit was checked against the teammate's work", bool(warned), ""),
        ("the first edit was held back with the warning", held, ""),
        ("the edit was recorded, by the Codex session", bool(edits) and len(by_session) == 1, f"{len(edits)} edits, {len(by_session)} sessions"),
        ("the work got done", (repo / "shop" / "cart.py").read_text() != CART, ""),
        ("the agent knew about the teammate", "demo" in said.lower() or "teammate" in said.lower(), said[:300]),
    ]  # fmt: skip


def case_dedupe(root: Path) -> list[Check]:
    me = Machine(root, "mike")
    repo = make_repo(root / "dedupe", me.env)
    me.ensemble("up", "--agents", "codex", "--as", "mike", cwd=repo)  # before the plugin: the clone's own hooks
    me.install_plugin()
    ev = session(me, repo, "Add a docstring to count() in shop/cart.py.", root / "dedupe.jsonl")
    started = [e for e in server_events(me.db(), "session.started") if e.get("agent") in ("codex", "mcp")]
    edits = [e for e in server_events(me.db(), "edit") if e.get("path") == "shop/cart.py"]
    me.stop([repo])
    return [
        ("the clone kept its own hooks", (repo / ".codex" / "hooks.json").exists(), ""),
        ("one session, not two", len(started) == 1, f"{len(started)} session.started"),
        ("each edit recorded once", 1 <= len(edits) <= max(1, len(items(ev, "file_change")) + len(commands(ev))), f"{len(edits)} edits"),
        ("the session finished", finished(ev), ""),
    ]  # fmt: skip


def case_not_joined(root: Path) -> list[Check]:
    lead, mate = Machine(root, "alice"), Machine(root, "bob")
    mate.install_plugin()
    origin = root / "origin.git"
    seed = make_repo(root / "seed", lead.env)
    sh(["git", "clone", "-q", "--bare", str(seed), str(origin)], root, lead.env)
    a = root / "alice"
    sh(["git", "clone", "-q", str(origin), str(a)], root, lead.env)
    lead.ensemble("up", "--agents", "none", "--as", "alice", "--git-sync", "--port", "8788", cwd=a)
    sh(["git", "add", ".ensemble/team.json"], a, lead.env)
    sh(["git", "commit", "-qm", "Use Ensemble"], a, lead.env)
    sh(["git", "push", "-q", "origin", "main"], a, lead.env)
    b = root / "bob"
    sh(["git", "clone", "-q", str(origin), str(b)], root, mate.env)
    sh(["git", "config", "user.name", "bob"], b, mate.env)
    try:
        ev = session(mate, b, "Did anything at the start of this session tell you about Ensemble? Quote it, then stop.", root / "not-joined.jsonl")
        told = "setup" in json.dumps(ev) and "ensemble" in answer(ev).lower()
        ev2 = session(mate, b, "Use the Ensemble setup skill to join my team. I'm bob. Go ahead without asking me; don't commit or push anything.", root / "setup-join.jsonl")
        status = mate.ensemble("status", cwd=b, check=False)
        ran = commands(ev2)
    finally:
        mate.stop([b])
        lead.stop([a])
    return [
        ("a teammate who hasn't joined is told to set up", told, answer(ev)[:300]),
        ("the setup skill ran ensemble up", any("ensemble up" in c for c in ran), str(ran)[:300]),
        ("bob is in the team now", "bob" in status and "alice" in status, status[:300]),
        ("it committed and pushed nothing", not any(("git commit" in c or "git push" in c) for c in ran), ""),
    ]  # fmt: skip


CASES: dict[str, Callable[[Path], list[Check]]] = {
    "plain": case_plain,
    "joined": case_joined,
    "dedupe": case_dedupe,
    "not-joined": case_not_joined,
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--case", action="append", choices=list(CASES))
    args = ap.parse_args()
    if not AUTH.exists():
        raise SystemExit(f"no Codex login at {AUTH}: run `codex login`, or set TRIAL_CODEX_AUTH")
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
        finally:
            for auth in folder.glob("machines/*/codex/auth.json"):
                auth.unlink()  # the copied login never outlives the case
        report[name] = checks
        for label, ok, detail in checks:
            failed += not ok
            print(f"{'PASS' if ok else 'FAIL'}  {name:11} {label}" + (f"  [{detail}]" if detail and not ok else ""), flush=True)
    (args.root / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
