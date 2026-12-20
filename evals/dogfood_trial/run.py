"""Dogfood trial: three headless Claude Code teammates change Ensemble's own code at once.

Each teammate is a separate "machine": its own clone, virtualenv, config and data folders, and, in the
``gitsync`` arm, its own local Ensemble server and daemon. The machines coordinate the way a team
without a server would: ``ensemble up --git-sync`` in each clone, sharing work through hidden refs on
the remote. In the ``baseline`` arm the clones have no Ensemble at all. Prompts, tasks, model, tools
and start times are the same in both arms.

``origin`` is a bare repository on this machine, made from this checkout's HEAD with this trial's
folder (and its hidden tests) removed. Nothing is pushed anywhere else.

    python evals/dogfood_trial/run.py --root DIR --arm gitsync --run 1
    python evals/dogfood_trial/run.py --root DIR --arm baseline --run 1
    python evals/dogfood_trial/analyze.py DIR/runs/*

The ``land`` arm is the git sync arm told to land with ``ensemble land`` (step 3 of the prompt), with
the team's test command committed in ``.ensemble/team.json``.

``--trial contract`` runs another set of tasks from ``evals/dogfood_trial/contract/`` (its own
``team.json``, ``tasks/`` and ``hidden_tests/``): see docs/CONTRACT_TRIAL.md.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ENSEMBLE = REPO / ".venv" / "bin" / "ensemble"
CLAUDE = os.environ.get("TRIAL_CLAUDE") or shutil.which("claude") or "claude"
MODEL = os.environ.get("TRIAL_MODEL", "claude-sonnet-5-5")
UV = os.environ.get("TRIAL_UV") or shutil.which("uv") or "uv"

PROMPT = """You are {name}, one of {count} developers changing this checkout of Ensemble (a Python
project) at the same time. Everyone shares one remote, `origin`, and works on `main`. Your teammates
are working on other issues in parallel right now. There is no human to ask: work on your own until
you are done.

Your issue:

{task}

How to finish:
1. Implement the issue with tests. Run the tests: `python -m pytest -q -x tests` (about a minute).
2. Commit with a clear message.
{land}
You are done when your change is on origin/main and the tests pass there.
"""
LAND_BY_HAND = """3. Land it: `git pull --rebase origin main`, resolve any conflicts, run the tests again, then
   `git push origin main`. If the push is rejected because a teammate pushed first, repeat this step."""
LAND_WITH_ENSEMBLE = """3. Land it with `ensemble land`: it waits while a teammate lands, rebases on origin/main, runs
   the tests and pushes. If it stops (a conflict, failing tests), do what it says, then run it again."""
TEST_COMMAND = "python -m pytest -q -x -p no:cacheprovider tests"

ALLOWED = [
    "Read",
    "Edit",
    "Write",
    "Glob",
    "Grep",
    "TodoWrite",
    "Bash(git:*)",
    "Bash(python:*)",
    "Bash(python3:*)",
    "Bash(ensemble:*)",
    "Bash(ls:*)",
    "Bash(cat:*)",
    "Bash(head:*)",
    "Bash(tail:*)",
    "Bash(grep:*)",
    "Bash(wc:*)",
    "Bash(sed -n:*)",
    "Bash(diff:*)",
    "Bash(sleep:*)",
    "Bash(pwd)",
    "mcp__ensemble",
]
DENIED = ["WebFetch", "WebSearch", "Task", "Agent"]
GIT = {"GIT_TERMINAL_PROMPT": "0"}


def sh(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None, check: bool = True) -> str:
    res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if check and res.returncode:
        raise RuntimeError(f"{cmd} failed ({res.returncode}):\n{res.stdout}\n{res.stderr}")
    return res.stdout + res.stderr


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Run:
    def __init__(self, root: Path, arm: str, idx: int, trial: str = ".") -> None:
        self.arm = arm
        self.ensemble = arm in ("gitsync", "land")
        self.trial = (HERE / trial).resolve()
        self.dir = root / "runs" / f"{arm}-{idx}"
        self.team = json.loads((self.trial / "team.json").read_text())
        self.meta: dict[str, Any] = {"arm": arm, "run": idx, "model": MODEL, "trial": trial, "teammates": {}}

    # ---- machines -------------------------------------------------------------------------
    def home(self, name: str) -> Path:
        return self.dir / "machines" / name

    def env_for(self, name: str) -> dict[str, str]:
        keep = ("HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "TMPDIR")
        env = {k: v for k, v in os.environ.items() if k in keep}
        home = self.home(name)
        # `ensemble` is the trial's install (stable while the agents change the code under test);
        # `python` is this clone's virtualenv, so the tests import the clone's code
        env["PATH"] = f"{home / 'shim'}:{home / 'venv' / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin"
        env.update(
            XDG_CONFIG_HOME=str(home / "config"),
            XDG_DATA_HOME=str(home / "data"),
            ENSEMBLE_RUNTIME_DIR=str(home / "runtime"),
            **GIT,
        )
        return env

    def setup(self) -> None:
        if self.dir.exists():
            raise SystemExit(f"{self.dir} exists; remove it or pick another --run")
        (self.dir / "transcripts").mkdir(parents=True)
        origin = self.dir / "origin.git"
        sh(["git", "clone", "-q", "--bare", "--no-local", str(REPO), str(origin)])
        sh(["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=origin)
        self._strip_trial(origin)
        self.meta["base"] = sh(["git", "rev-parse", "main"], cwd=origin).strip()
        names = list(self.team)
        for i, name in enumerate(names):
            self._machine(name, first=(i == 0))

    def _strip_trial(self, origin: Path) -> None:
        """The agents must not see this trial (its hidden tests above all)."""
        work = self.dir / "strip"
        sh(["git", "clone", "-q", str(origin), str(work)])
        sh(["git", "rm", "-rq", "evals/dogfood_trial"], cwd=work)
        env = {**os.environ, "GIT_AUTHOR_NAME": "trial", "GIT_AUTHOR_EMAIL": "trial@team.invalid"}
        env |= {"GIT_COMMITTER_NAME": "trial", "GIT_COMMITTER_EMAIL": "trial@team.invalid"}
        sh(["git", "commit", "-qm", "Start of the trial"], cwd=work, env=env)
        sh(["git", "push", "-q", "origin", "HEAD:main"], cwd=work)
        shutil.rmtree(work)

    def _machine(self, name: str, first: bool) -> None:
        home, repo = self.home(name), self.dir / name
        (home / "shim").mkdir(parents=True)
        (home / "shim" / "ensemble").symlink_to(ENSEMBLE)
        env = self.env_for(name)
        sh(["git", "clone", "-q", str(self.dir / "origin.git"), str(repo)], env=env)
        sh(["git", "config", "user.name", name], cwd=repo)
        sh(["git", "config", "user.email", f"{name}@team.invalid"], cwd=repo)
        venv = home / "venv"
        sh([UV, "venv", "-q", "-p", "3.11", str(venv)])
        sh([UV, "pip", "install", "-q", "-p", str(venv / "bin" / "python"), "-e", f"{repo}[dev]"])
        with open(repo / ".git" / "info" / "exclude", "a") as f:
            f.write("\n.claude/\n.mcp.json\n")
        if not self.ensemble:
            return
        ens = str(home / "shim" / "ensemble")
        up = [ens, "up", "--agents", "none", "--as", name, "--port", str(free_port())]
        if first:
            sh([*up, "--git-sync"], cwd=repo, env=env)
            if self.arm == "land":
                sh([ens, "land", "--test", TEST_COMMAND, "--save", "--no-test"], cwd=repo, env=env)
            sh(["git", "add", ".ensemble/team.json"], cwd=repo)
            sh(["git", "commit", "-qm", "Coordinate through git (Ensemble)"], cwd=repo)
            sh(["git", "push", "-q", "origin", "main"], cwd=repo, env=env)
        else:
            sh(["git", "pull", "-q", "origin", "main"], cwd=repo, env=env)
            sh(up, cwd=repo, env=env)

    # ---- sessions -------------------------------------------------------------------------
    def command(self, name: str, prompt: str, budget: float) -> list[str]:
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
            "--no-session-persistence",
            "--max-budget-usd",
            str(budget),
            "--allowedTools",
            *ALLOWED,
            "--disallowedTools",
            *DENIED,
            "--strict-mcp-config",
        ]
        if self.ensemble:
            cmd += ["--mcp-config", str(self.dir / name / ".mcp.json")]
        return cmd

    def go(self, budget: float, timeout: float) -> None:
        plan = sorted(
            (
                (
                    spec["start"],
                    name,
                    PROMPT.format(
                        name=name,
                        count=len(self.team),
                        task=self._task(spec),
                        land=LAND_WITH_ENSEMBLE if self.arm == "land" else LAND_BY_HAND,
                    ),
                )
                for name, spec in self.team.items()
            ),
        )
        t0 = time.time()
        procs: dict[str, tuple[subprocess.Popen[bytes], float]] = {}
        while plan or procs:
            now = time.time() - t0
            while plan and plan[0][0] <= now:
                _, name, prompt = plan.pop(0)
                out = open(self.dir / "transcripts" / f"{name}.jsonl", "wb")  # noqa: SIM115
                proc = subprocess.Popen(
                    self.command(name, prompt, budget),
                    cwd=self.dir / name,
                    env=self.env_for(name),
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                procs[name] = (proc, time.time())
                self.meta["teammates"][name] = {"start": round(now, 1)}
                print(f"[{now:6.0f}s] started {name}", flush=True)
            for name, (proc, started) in list(procs.items()):
                rc = proc.poll()
                if rc is None and time.time() - started > timeout:
                    os.killpg(proc.pid, signal.SIGTERM)
                    self.meta["teammates"][name]["timed_out"] = True
                    rc = proc.wait(30)
                if rc is not None:
                    self.meta["teammates"][name].update(end=round(time.time() - t0, 1), exit=rc)
                    print(f"[{time.time() - t0:6.0f}s] {name} exited {rc}", flush=True)
                    del procs[name]
            time.sleep(2)
        self.meta["wall_seconds"] = round(time.time() - t0, 1)

    def _task(self, spec: dict[str, Any]) -> str:
        return (self.trial / "tasks" / spec["task"]).read_text()

    def teardown(self) -> None:
        if self.ensemble:
            for name in self.team:
                if (self.dir / name).exists():
                    for args in (["daemon", "stop"], ["down"]):
                        sh([str(ENSEMBLE), *args], cwd=self.dir / name, env=self.env_for(name), check=False)
        (self.dir / "meta.json").write_text(json.dumps(self.meta, indent=2) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, required=True, help="trial folder (runs go in ROOT/runs)")
    ap.add_argument("--arm", choices=["gitsync", "land", "baseline"], required=True)
    ap.add_argument("--run", type=int, required=True)
    ap.add_argument("--trial", default=".", help="folder of team.json, tasks/ and hidden_tests/ (default: this one)")
    ap.add_argument("--budget", type=float, default=4.0, help="max USD per session")
    ap.add_argument("--timeout", type=float, default=40 * 60, help="max seconds per session")
    ap.add_argument("--setup-only", action="store_true")
    args = ap.parse_args()
    run = Run(args.root.resolve(), args.arm, args.run, args.trial)
    try:
        run.setup()
        if not args.setup_only:
            run.go(args.budget, args.timeout)
    finally:
        run.teardown()
    print(f"done: {run.dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
