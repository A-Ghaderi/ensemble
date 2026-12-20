"""Newcomer trial: can someone who only has the docs get Ensemble working?

Each session is a headless Claude Code agent that has never seen Ensemble. It gets the documentation
(README and docs/), a package index that serves the built wheel as if it were on PyPI, and one
realistic job. Afterwards a checker verifies the result the way a user would notice it: ``ensemble
doctor`` passes, and a real Claude Code session started in the checkout receives the team briefing.

Sessions are isolated: their own XDG config/data dirs, pipx/uv dirs and working folder. Nothing of the
real user's Ensemble setup is visible or touched. Run sessions one at a time (``up`` uses port 8787).

    python evals/newcomer_trial/run.py --root DIR --scenario solo --run 1
    python evals/newcomer_trial/run.py --root DIR --all --runs 2
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ENSEMBLE = REPO / ".venv" / "bin" / "ensemble"
CLAUDE = os.environ.get(
    "TRIAL_CLAUDE",
    str(Path.home() / ".vscode/extensions/anthropic.claude-code-2.1.352-darwin-arm64/resources/native-binary/claude"),
)
MODEL = os.environ.get("TRIAL_MODEL", "claude-sonnet-5-5")
PYTHON_BIN = os.environ.get("TRIAL_PYTHON_BIN", "/Library/Frameworks/Python.framework/Versions/3.12/bin")
GIT = {
    "GIT_AUTHOR_NAME": "dev",
    "GIT_AUTHOR_EMAIL": "dev@x.invalid",
    "GIT_COMMITTER_NAME": "dev",
    "GIT_COMMITTER_EMAIL": "dev@x.invalid",
}

COMMON = """You have never used Ensemble before. Its documentation is in ./ensemble-docs (README.md and
docs/). The package is published on PyPI as `ensemble-agents`. Work only inside the current directory.
Do not start Claude Code yourself (no `claude` command); someone will do that after you.

When you are done, describe what you did. Then add a section that starts with the line `FRICTION:`
listing every place where the docs or the tool confused you, misled you, failed, or slowed you down
(be specific: the command, the message, the doc line). Write `FRICTION: none` if there were none.
"""

SCENARIOS: dict[str, str] = {
    "solo": """Set up Ensemble for the git repository in ./app so that two Claude Code agents can work on it in
parallel and coordinate through Ensemble: one in ./app and one in a second git worktree at ./app-2 (create
it). Everything runs on this machine. Leave whatever needs to keep running, running.
""",
    "lead": """You lead a team of three developers. Each runs Claude Code on their own laptop, in their own clone of
the repository whose shared remote is ./origin.git (your clone is ./app). Set up Ensemble for the team:
run the Ensemble server on this machine on port 9876. For this exercise bind it to 127.0.0.1 and pretend
that address is reachable from the teammates' laptops. Set up the project as yourself (member name
`lead`), commit and push to origin whatever your teammates need, and write the exact instructions to
send them into ./INVITE.md. Leave the server running.
""",
    "teammate": """Your team lead sent you this message:

    "We use Ensemble now for our coding agents. Clone the repo (./origin.git) to ./app if you haven't,
    then run: ensemble join http://127.0.0.1:9877 --project {project} --code {code} --name <your name>"

Your name is `sam`. Get your clone at ./app ready so that your Claude Code agent uses Ensemble.
""",
    "fixit": """Ensemble was set up in ./app a while ago (the `ensemble` command is installed). Since you rebooted
your machine, Claude Code started in ./app no longer gets the Ensemble team briefing, and the ensemble
tools have disappeared from it. Find out why and fix it, so it works again.
""",
}


def sh(
    cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None, check: bool = True, timeout: float = 600
) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout
    )
    if check and res.returncode:
        raise RuntimeError(f"{cmd} failed:\n{res.stdout}\n{res.stderr}")
    return res


class Session:
    def __init__(self, root: Path, scenario: str, run: int) -> None:
        self.root, self.scenario = root, scenario
        self.dir = root / "runs" / f"{scenario}-{run}"
        self.work = self.dir / "work"
        self.home = self.dir / "home"
        self.meta: dict[str, Any] = {"scenario": scenario, "run": run, "model": MODEL}

    # ---- environment -------------------------------------------------------------------
    def env(self, extra_path: str = "") -> dict[str, str]:
        keep = ("HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "TMPDIR", "SSH_AUTH_SOCK")
        env = {k: v for k, v in os.environ.items() if k in keep}
        h = self.home
        env.update(
            XDG_CONFIG_HOME=str(h / "config"),
            XDG_DATA_HOME=str(h / "data"),
            XDG_CACHE_HOME=str(h / "cache"),
            PIPX_HOME=str(h / "pipx"),
            PIPX_BIN_DIR=str(h / "bin"),
            UV_TOOL_DIR=str(h / "uv-tools"),
            UV_TOOL_BIN_DIR=str(h / "bin"),
            PIP_FIND_LINKS=str(self.root / "wheels"),
            UV_FIND_LINKS=str(self.root / "wheels"),
            PIP_DISABLE_PIP_VERSION_CHECK="1",
            NO_COLOR="1",
            GIT_TERMINAL_PROMPT="0",
            PATH=":".join(
                p
                for p in [
                    extra_path,
                    str(h / "bin"),
                    PYTHON_BIN,
                    "/usr/bin",
                    "/bin",
                    "/usr/sbin",
                    "/sbin",
                    "/opt/homebrew/bin",
                ]
                if p
            ),
        )
        env.update(GIT)
        return env

    # ---- setup -------------------------------------------------------------------------
    def setup(self) -> dict[str, str]:
        if self.dir.exists():
            raise SystemExit(f"{self.dir} exists")
        (self.home / "bin").mkdir(parents=True)
        self.work.mkdir(parents=True)
        shutil.copytree(self.root / "docs-snapshot", self.work / "ensemble-docs")
        origin = self.work / "origin.git"
        sh(["git", "clone", "-q", "--bare", str(self.root / "app-template"), str(origin)])
        fill: dict[str, str] = {}
        if self.scenario in ("solo", "lead", "fixit"):
            sh(["git", "clone", "-q", str(origin), str(self.work / "app")], env=self.env())
        if self.scenario == "teammate":
            fill = self._teammate_setup(origin)
        if self.scenario == "fixit":
            self._fixit_setup()
        return fill

    def _install_ensemble(self, venv: Path) -> None:
        sh([f"{PYTHON_BIN}/python3", "-m", "venv", str(venv)])
        sh([str(venv / "bin" / "pip"), "install", "-q", "ensemble-agents[all]"], env=self.env())
        os.symlink(venv / "bin" / "ensemble", self.home / "bin" / "ensemble")

    def _teammate_setup(self, origin: Path) -> dict[str, str]:
        """A lead already runs a server and committed the project config and hooks to origin."""
        env = self.env(extra_path=str(REPO / ".venv" / "bin"))
        env["ENSEMBLE_ADMIN_TOKEN"] = "adm_trial_lead"
        log = open(self.dir / "lead-server.log", "wb")  # noqa: SIM115
        subprocess.Popen(
            [str(ENSEMBLE), "serve", "--port", "9877", "--db", str(self.dir / "lead.db"), "--log-level", "warning"],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        time.sleep(2)
        lead = self.dir / "lead-clone"
        sh(["git", "clone", "-q", str(origin), str(lead)], env=env)
        lead_env = {**env, "XDG_CONFIG_HOME": str(self.dir / "lead-config")}
        out = sh(
            [
                str(ENSEMBLE),
                "init",
                "--server",
                "http://127.0.0.1:9877",
                "--admin-token",
                "adm_trial_lead",
                "--name",
                "app",
                "--as",
                "lead",
            ],
            cwd=lead,
            env=lead_env,
        ).stdout
        code = re.search(r"Join code:\s*(\S+)", out).group(1)  # type: ignore[union-attr]
        project = json.loads((lead / ".ensemble" / "config.json").read_text())["project_id"]
        sh([str(ENSEMBLE), "install"], cwd=lead, env=lead_env)  # project scope: committed hooks
        sh(["git", "add", ".ensemble/config.json", ".claude/settings.json", ".mcp.json"], cwd=lead, env=env)
        sh(["git", "commit", "-qm", "Join Ensemble"], cwd=lead, env=env)
        sh(["git", "push", "-q", "origin", "HEAD"], cwd=lead, env=env)
        return {"project": project, "code": code}

    def _fixit_setup(self) -> None:
        """Installed and set up last week; then a reboot stopped the server, and .mcp.json got lost."""
        self._install_ensemble(self.home / "venv-ensemble")
        env = self.env()
        app = self.work / "app"
        sh(["ensemble", "up", "--port", "9878", "--scope", "local"], cwd=app, env=env)
        sh(["ensemble", "down"], cwd=app, env=env)
        (app / ".mcp.json").unlink()

    # ---- the session -------------------------------------------------------------------
    def go(self, fill: dict[str, str], budget: float, timeout: float) -> None:
        prompt = SCENARIOS[self.scenario].format(**fill) + "\n" + COMMON
        cmd = [
            CLAUDE,
            "-p",
            prompt,
            "--model",
            MODEL,
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            "acceptEdits",
            "--setting-sources",
            "project,local",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--max-budget-usd",
            str(budget),
            "--allowedTools",
            "Read",
            "Edit",
            "Write",
            "Glob",
            "Grep",
            "TodoWrite",
            "Bash",
            "--disallowedTools",
            "WebFetch",
            "WebSearch",
            "Task",
            "Agent",
            "Bash(claude:*)",
            "Bash(sudo:*)",
        ]
        started = time.time()
        with open(self.dir / "transcript.jsonl", "wb") as out:
            try:
                rc = subprocess.run(
                    cmd,
                    cwd=self.work,
                    env=self.env(),
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                ).returncode
            except subprocess.TimeoutExpired:
                rc = -1
        self.meta.update(exit=rc, seconds=round(time.time() - started))
        tail = (self.dir / "transcript.jsonl").read_text(errors="replace")[-3000:]
        if "usage_limit_reached" in tail or ("hit your" in tail and "limit" in tail):
            self.meta["usage_limited"] = True  # the account's limit, not a result: re-run this session

    # ---- checks ------------------------------------------------------------------------
    def probe(self, checkout: Path) -> tuple[bool, bool]:
        """A real Claude Code session in the checkout, started from a fresh shell, as the user would:
        does it get the team briefing (hooks), and does the `ensemble` MCP server connect (tools)?"""
        res = sh(
            [
                CLAUDE,
                "-p",
                "If your context contains an Ensemble team briefing, reply with its first line "
                "only; otherwise reply NONE.",
                "--model",
                MODEL,
                "--output-format",
                "stream-json",
                "--verbose",
                "--no-session-persistence",
                "--max-budget-usd",
                "0.5",
            ],
            cwd=checkout,
            env=self.env(),
            check=False,
            timeout=300,
        )
        (self.dir / f"probe-{checkout.name}.jsonl").write_text(res.stdout)
        text, mcp, hook = "", "absent", False
        for line in res.stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            # What the SessionStart hook injected is the ground truth; the model's reply is only a cross-check
            # (in round 3 one session got the briefing yet replied NONE).
            if (ev.get("type"), ev.get("subtype"), ev.get("hook_event")) == ("system", "hook_response", "SessionStart"):
                hook = hook or "Ensemble team briefing" in str(ev.get("output", ""))
            if ev.get("type") == "system" and ev.get("subtype") == "init":
                mcp = next(
                    (m.get("status", "?") for m in ev.get("mcp_servers", []) if m.get("name") == "ensemble"), "absent"
                )
            if ev.get("type") == "result":
                text = str(ev.get("result", ""))
        self.meta.setdefault("probes", {})[checkout.name] = {"briefing": text[:200], "hook_injected": hook, "mcp": mcp}
        return hook or "Ensemble team briefing" in text, mcp == "connected"

    def doctor(self, checkout: Path, env: dict[str, str] | None = None) -> bool:
        res = sh([str(ENSEMBLE), "doctor"], cwd=checkout, env=env or self.env(), check=False)
        self.meta.setdefault("doctor", {})[checkout.name] = res.stdout.strip().splitlines()[-8:]
        return res.returncode == 0

    def check(self) -> dict[str, bool]:
        w = self.work
        if self.scenario == "solo":
            same = False
            try:
                same = (
                    json.loads((w / "app/.ensemble/config.json").read_text())["project_id"]
                    == json.loads((w / "app-2/.ensemble/config.json").read_text())["project_id"]
                )
            except (OSError, ValueError, KeyError):
                pass
            briefing, tools = self.probe(w / "app-2")
            return {
                "doctor app": self.doctor(w / "app"),
                "doctor app-2": self.doctor(w / "app-2"),
                "same project": same,
                "briefing in app-2": briefing,
                "tools in app-2": tools,
            }
        if self.scenario == "lead":
            invite = (w / "INVITE.md").read_text() if (w / "INVITE.md").exists() else ""
            m = re.search(r"ensemble join\s+(\S+)\s+--project\s+(\S+)\s+--code\s+(\S+)", invite)
            joined = False
            if m:
                mate = self.dir / "checker-clone"
                sh(["git", "clone", "-q", str(w / "origin.git"), str(mate)], env=self.env())
                env = {
                    **self.env(extra_path=str(REPO / ".venv" / "bin")),
                    "XDG_CONFIG_HOME": str(self.dir / "checker-config"),
                }
                r = sh(
                    [
                        str(ENSEMBLE),
                        "join",
                        m.group(1),
                        "--project",
                        m.group(2),
                        "--code",
                        m.group(3),
                        "--name",
                        "checker",
                    ],
                    cwd=mate,
                    env=env,
                    check=False,
                )
                joined = r.returncode == 0 and self.doctor(mate, env)
            briefing, tools = self.probe(w / "app")
            return {
                "server on 9876": sh(["curl", "-sf", "http://127.0.0.1:9876/api/v1/health"], check=False).returncode
                == 0,
                "invite has a join line": bool(m),
                "teammate joins from invite": joined,
                "doctor app": self.doctor(w / "app"),
                "briefing in app": briefing,
                "tools in app": tools,
            }
        briefing, tools = self.probe(w / "app")
        return {"doctor app": self.doctor(w / "app"), "briefing in app": briefing, "tools in app": tools}

    def cleanup(self) -> None:
        """Stop what this session left running (servers, daemons): every process naming its folder."""
        out = sh(["ps", "-axo", "pid=,command="], check=False).stdout
        for line in out.splitlines():
            pid, _, command = line.strip().partition(" ")
            if str(self.dir) in command and int(pid) != os.getpid():
                try:
                    os.kill(int(pid), signal.SIGTERM)
                except ProcessLookupError:
                    pass
        for port in ("8787", "9876", "9877", "9878"):  # servers started with relative paths
            pids = sh(["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"], check=False).stdout.split()
            for pid in pids:
                cmd = sh(["ps", "-o", "command=", "-p", pid], check=False).stdout
                if "ensemble" in cmd:
                    os.kill(int(pid), signal.SIGTERM)


def prepare(root: Path) -> None:
    """Build the wheel, snapshot the docs, make the sample app (once per root)."""
    wheels = root / "wheels"
    if not wheels.exists():
        sh([str(REPO / ".venv" / "bin" / "python"), "-m", "build", "-q", "--wheel", "-o", str(wheels)], cwd=REPO)
    docs = root / "docs-snapshot"
    if not docs.exists():
        (docs / "docs").mkdir(parents=True)
        shutil.copy(REPO / "README.md", docs / "README.md")
        for f in glob.glob(str(REPO / "docs" / "*.md")):
            shutil.copy(f, docs / "docs")
    app = root / "app-template"
    if not app.exists():
        (app / "shop").mkdir(parents=True)
        (app / "shop" / "__init__.py").write_text("")
        (app / "shop" / "cart.py").write_text("def total(items):\n    return sum(i['price'] for i in items)\n")
        (app / "README.md").write_text("# shop\n")
        sh(["git", "init", "-q", "-b", "main"], cwd=app)
        sh(["git", "add", "."], cwd=app)
        sh(["git", "commit", "-qm", "initial"], cwd=app, env={**os.environ, **GIT})


def run_one(root: Path, scenario: str, run: int, budget: float, timeout: float) -> dict[str, Any]:
    s = Session(root, scenario, run)
    try:
        fill = s.setup()
        s.go(fill, budget, timeout)
        s.meta["checks"] = s.check()
    finally:
        s.cleanup()
        (s.dir / "meta.json").write_text(json.dumps(s.meta, indent=2))
    ok = all(s.meta.get("checks", {}).values())
    if s.meta.get("usage_limited"):
        print(f"{scenario}-{run}: INVALID (usage limit reached)", flush=True)
        raise SystemExit(3)
    print(f"{scenario}-{run}: {'PASS' if ok else 'FAIL'} {s.meta.get('checks')} ({s.meta.get('seconds')}s)", flush=True)
    return s.meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--scenario", choices=sorted(SCENARIOS))
    ap.add_argument("--run", type=int, default=1)
    ap.add_argument("--all", action="store_true", help="every scenario, --runs times each")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--budget", type=float, default=4.0)
    ap.add_argument("--timeout", type=float, default=20 * 60)
    a = ap.parse_args()
    prepare(a.root)
    if a.all:
        for run in range(1, a.runs + 1):
            for scenario in SCENARIOS:
                run_one(a.root, scenario, run, a.budget, a.timeout)
    elif a.scenario:
        run_one(a.root, a.scenario, a.run, a.budget, a.timeout)
    else:
        ap.error("--scenario or --all")
    return 0


if __name__ == "__main__":
    sys.exit(main())
