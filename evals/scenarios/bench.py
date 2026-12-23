"""Scenario benchmark: small projects where two or three headless Claude Code teammates change the same
code at once, in two arms.

* ``baseline``: plain git. Agents land by hand (``git pull --rebase``, tests, ``git push``).
* ``ensemble``: every machine runs Ensemble over git sync, and agents land with ``ensemble land``.

Each scenario (``scenarios/<id>/scenario.json``) names a fixture project (``projects/<name>``), the
agents' issues, and hidden checks: one per issue and a ``together`` check that both changes still work
on the final ``origin/main``. Control scenarios (``"collides": false``) have issues that don't touch
each other: they measure false alarms and overhead.

    python evals/scenarios/validate.py                       # every check fails before, passes on the reference
    python evals/scenarios/bench.py sweep --root DIR --runs 3 --jobs 6
    python evals/scenarios/bench.py report --root DIR

Two modes. ``sprint``: everyone starts within seconds of each other on a fresh checkout (small tasks
take agents seconds, so most of the time one lands before the other has started). ``inflight``: the
first teammate's change is already in their working tree, uncommitted (``scenarios/<id>/inflight``),
as if their agent had been working for a while; the others start on top, and the first teammate's
agent resumes after ``INFLIGHT_RESUME`` seconds (or the scenario's ``resume``) to finish and land it.
Use a separate ``--root`` per mode.

The sweep resumes: runs that have a ``score.json`` are skipped. Agents' transcripts, each machine's
Ensemble database and the final checkout stay in ``DIR/runs/<scenario>/<arm>-<n>``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECTS = HERE / "projects"
SCENARIOS = HERE / "scenarios"
sys.path.insert(0, str(HERE.parent / "dogfood_trial"))
import analyze  # noqa: E402
import run as trial  # noqa: E402

ARMS = ("baseline", "ensemble", "plugin", "judge")
"""``judge``: Ensemble with the semantic judge on (``up --judge claude-code``), as a Claude Code user gets it."""
"""``plugin``: Ensemble with its hooks from the Claude Code plugin (plugins/ensemble), not the clone."""
PLUGIN = HERE.parents[1] / "plugins" / "ensemble"
INFLIGHT_RESUME = 45
"""In ``inflight`` mode, when the first teammate's agent picks its change back up (seconds)."""
RESUME = """You started on this earlier: your change so far is in your working tree, not committed yet. Check
it, finish it (tests included), then follow the steps below."""
LANGUAGE_TOOLS = {"Ruby": ["Bash(ruby:*)"]}
SEED_IDENTITY = {"GIT_AUTHOR_NAME": "seed", "GIT_AUTHOR_EMAIL": "seed@team.invalid"}
SEED_IDENTITY |= {"GIT_COMMITTER_NAME": "seed", "GIT_COMMITTER_EMAIL": "seed@team.invalid"}

PROMPT = """You are {name}, one of {count} developers changing this checkout of {project}, a small
{language} project, at the same time. Everyone shares one remote, `origin`, and works on `main`. Your
teammates are working on other issues in parallel right now. There is no human to ask: work on your own
until you are done.

Your issue:

{task}

How to finish:
1. Implement the issue with tests. Run the tests: `{test}`.
2. Commit with a clear message.
{land}
You are done when your change is on origin/main and the tests pass there.
"""


class Scenario:
    def __init__(self, ident: str) -> None:
        self.id = ident
        self.dir = SCENARIOS / ident
        spec = json.loads((self.dir / "scenario.json").read_text())
        self.title: str = spec["title"]
        self.category: str = spec["category"]
        self.collides: bool = spec["collides"]
        self.project: str = spec["project"]
        self.project_dir = PROJECTS / self.project
        project = json.loads((self.project_dir / "bench.json").read_text())
        self.language: str = project["language"]
        self.test: str = spec.get("test", project["test"])
        """What agents are told to run, and what ``ensemble land`` runs."""
        self.suite: str = project.get("suite", self.test)
        """The project's full suite, for grading (a project may tell agents to run only part of it)."""
        self.resume: float = spec.get("resume", INFLIGHT_RESUME)
        """In ``inflight`` mode, when the first teammate's agent picks its change back up (seconds)."""
        self.hidden_cmd: str = project["hidden_cmd"]
        self.hidden_dir: str = project["hidden_dir"]
        self.hidden_name: str = project["hidden_name"]
        self.team: dict[str, dict[str, Any]] = spec["team"]
        self.checks: dict[str, str] = spec["checks"]
        self.inflight = (self.dir / "inflight").is_dir()
        """Whether the first teammate's change can start in flight (``--mode inflight``)."""
        self.inflight_prompt: bool = spec.get("inflight_prompt", False)
        """In flight, whether the first teammate's agent had already been given its issue: with Ensemble,
        its prompt is shared as its session's focus, as a running agent's would be."""
        self.duplicate: dict[str, Any] = spec.get("duplicate", {})
        """Duplicated work: ``core`` files that only the first teammate's change should need (edits to
        them by the others count), or a ``script`` in ``hidden/`` that prints how many implementations
        the final code has (1 when nothing was built twice)."""

    def seed(self, repo: Path) -> None:
        """The scenario's changes to the project before anyone starts (a bug to find, say)."""
        if (self.dir / "seed").is_dir():
            overlay(self.dir / "seed", repo)

    def place_hidden(self, repo: Path, label: str, file: str) -> Path:
        dest = repo / self.hidden_dir / self.hidden_name.format(label=label)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.dir / "hidden" / file, dest)
        return dest


def overlay(src: Path, repo: Path) -> None:
    """Copy *src*'s files over *repo*, then delete the files its ``.delete`` lists (one per line)."""
    shutil.copytree(src, repo, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".delete"))
    deleted = src / ".delete"
    for rel in deleted.read_text().split() if deleted.exists() else []:
        (repo / rel).unlink()


def all_scenarios() -> list[Scenario]:
    return [Scenario(d.name) for d in sorted(SCENARIOS.iterdir()) if (d / "scenario.json").exists()]


def tool_env(pyenv: Path) -> dict[str, str]:
    keep = ("HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "TMPDIR")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["PATH"] = f"{pyenv / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


class ScenarioRun(trial.Run):
    def __init__(self, root: Path, sc: Scenario, arm: str, idx: int, pyenv: Path, mode: str = "sprint") -> None:
        self.sc = sc
        self.mode = mode
        self.arm = arm
        self.ensemble = arm in ("ensemble", "plugin", "judge")
        self.plugin = arm == "plugin"
        self.judge = arm == "judge"
        self.trial = sc.dir
        self.dir = root / "runs" / sc.id / f"{arm}-{idx}"
        self.team = {name: dict(spec) for name, spec in sc.team.items()}
        if mode == "inflight":
            first, *rest = self.team
            self.team[first]["start"] = sc.resume
            for i, name in enumerate(rest):
                self.team[name]["start"] = 5 * i
        self.pyenv = pyenv
        self.allowed = trial.ALLOWED + LANGUAGE_TOOLS.get(sc.language, [])
        self.meta: dict[str, Any] = {
            "arm": arm,
            "run": idx,
            "model": trial.MODEL,
            "scenario": sc.id,
            "category": sc.category,
            "collides": sc.collides,
            "mode": mode,
            "teammates": {},
        }

    def env_for(self, name: str) -> dict[str, str]:
        env = super().env_for(name)
        env["PATH"] = f"{self.home(name) / 'shim'}:{self.pyenv / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def setup(self) -> None:
        if self.dir.exists():
            raise SystemExit(f"{self.dir} exists; remove it or pick another --run")
        (self.dir / "transcripts").mkdir(parents=True)
        origin = self.dir / "origin.git"
        trial.sh(["git", "init", "-q", "--bare", "-b", "main", str(origin)])
        seed = self.dir / "seed"
        shutil.copytree(self.sc.project_dir, seed, ignore=shutil.ignore_patterns("bench.json", "__pycache__"))
        self.sc.seed(seed)
        env = {**os.environ, **SEED_IDENTITY}
        trial.sh(["git", "init", "-q", "-b", "main"], cwd=seed)
        trial.sh(["git", "add", "-A"], cwd=seed)
        trial.sh(["git", "commit", "-qm", f"Start of {self.sc.project}"], cwd=seed, env=env)
        trial.sh(["git", "push", "-q", str(origin), "main"], cwd=seed)
        shutil.rmtree(seed)
        for i, name in enumerate(self.team):
            self._machine(name, first=(i == 0))
        if self.mode == "inflight":
            self._in_flight()
        # after Ensemble's own setup commit: commits counted from here are the agents'
        self.meta["base"] = trial.sh(["git", "rev-parse", "main"], cwd=origin).strip()

    def _machine(self, name: str, first: bool) -> None:
        home, repo = self.home(name), self.dir / name
        (home / "shim").mkdir(parents=True)
        (home / "shim" / "ensemble").symlink_to(trial.ENSEMBLE)
        if self.judge:  # the judge asks through the same Claude Code CLI and login as the agents
            (home / "shim" / "claude").symlink_to(trial.CLAUDE)
        env = self.env_for(name)
        trial.sh(["git", "clone", "-q", str(self.dir / "origin.git"), str(repo)], env=env)
        trial.sh(["git", "config", "user.name", name], cwd=repo)
        trial.sh(["git", "config", "user.email", f"{name}@team.invalid"], cwd=repo)
        with open(repo / ".git" / "info" / "exclude", "a") as f:
            f.write("\n.claude/\n.mcp.json\n__pycache__/\n.pytest_cache/\n")
        if not self.ensemble:
            return
        if self.plugin:  # as `/plugin install ensemble@ensemble --scope local` records it: `up` then writes no hooks
            (repo / ".claude").mkdir(exist_ok=True)
            (repo / ".claude" / "settings.local.json").write_text('{"enabledPlugins": {"ensemble@ensemble": true}}\n')
        ens = str(home / "shim" / "ensemble")
        up = [ens, "up", "--agents", "none", "--as", name, "--port", str(trial.free_port())]
        if self.judge:
            up += ["--judge", "claude-code"]
        if first:
            trial.sh([*up, "--git-sync"], cwd=repo, env=env)
            trial.sh([ens, "land", "--test", self.sc.test, "--save", "--no-test"], cwd=repo, env=env)
            trial.sh(["git", "add", ".ensemble/team.json"], cwd=repo)
            trial.sh(["git", "commit", "-qm", "Coordinate through git (Ensemble)"], cwd=repo)
            trial.sh(["git", "push", "-q", "origin", "main"], cwd=repo, env=env)
        else:
            trial.sh(["git", "pull", "-q", "origin", "main"], cwd=repo, env=env)
            trial.sh(up, cwd=repo, env=env)

    def command(self, name: str, prompt: str, budget: float) -> list[str]:
        cmd = super().command(name, prompt, budget)
        return [*cmd, "--plugin-dir", str(PLUGIN)] if self.plugin else cmd

    def _in_flight(self) -> None:
        """The first teammate's change is already in their working tree, uncommitted, as if their agent
        had been at it for a while. With Ensemble, their daemon sees it written (as an editor's edit)
        and git sync carries it to the others before anyone starts."""
        first, *rest = self.team
        repo, env = self.dir / first, self.env_for(first)
        ens = str(self.home(first) / "shim" / "ensemble")
        if self.ensemble:
            trial.sh([ens, "daemon", "start"], cwd=repo, env=env)
            time.sleep(4)  # its first scan is the baseline
        overlay(self.sc.dir / "inflight", repo)
        if not self.ensemble:
            return
        if self.sc.inflight_prompt:  # the agent that wrote it was given its issue: that is its focus
            payload = {"session_id": f"inflight-{first}", "cwd": str(repo), "hook_event_name": "UserPromptSubmit"}
            payload["prompt"] = (self.sc.dir / "tasks" / self.team[first]["task"]).read_text()
            subprocess.run(
                [ens, "hook", "user-prompt-submit"], input=json.dumps(payload), cwd=repo, env=env,
                capture_output=True, text=True, check=True,
            )  # fmt: skip
        time.sleep(8)  # quiet for the debounce, then reported
        trial.sh([ens, "sync"], cwd=repo, env=env)
        for name in rest:
            trial.sh([str(self.home(name) / "shim" / "ensemble"), "sync"], cwd=self.dir / name, env=self.env_for(name))

    def prompt(self, name: str, spec: dict[str, Any]) -> str:
        task = (self.sc.dir / "tasks" / spec["task"]).read_text().strip()
        if self.mode == "inflight" and name == next(iter(self.team)):
            task += "\n\n" + RESUME
        return PROMPT.format(
            name=name,
            count=len(self.team),
            project=self.sc.project,
            language=self.sc.language,
            task=task,
            test=self.sc.test,
            land=trial.LAND_WITH_ENSEMBLE if self.ensemble else trial.LAND_BY_HAND,
        )


# ---- grading ---------------------------------------------------------------------------------
def shell(cmd: str, cwd: Path, env: dict[str, str], timeout: float = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S602 (commands from the scenario files)
        cmd, shell=True, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, check=False
    )


def grade(run: Path, sc: Scenario, meta: dict[str, Any], pyenv: Path) -> dict[str, Any]:
    """origin/main checked out fresh: the project's tests, then each hidden check on its own."""
    repo = run / "final"
    if repo.exists():
        shutil.rmtree(repo)
    trial.sh(["git", "clone", "-q", str(run / "origin.git"), str(repo)])
    log = trial.sh(["git", "log", "--format=%an", f"{meta['base']}..main"], cwd=repo).split()
    env = tool_env(pyenv)
    suite = shell(sc.suite, repo, env)
    checks = {}
    for label, file in sc.checks.items():
        dest = sc.place_hidden(repo, label, file)
        checks[label] = shell(sc.hidden_cmd.format(file=dest.relative_to(repo)), repo, env).returncode == 0
        dest.unlink()
    return {
        "commits": {n: log.count(n) for n in sorted(set(log))},
        "suite_passes": suite.returncode == 0,
        "suite_tail": (suite.stdout + suite.stderr).strip().splitlines()[-1:],
        "checks": checks,
    }


def alarms(db: Path, name: str) -> dict[str, int]:
    """Warnings this machine's Ensemble gave *name*, before edits and as notifications: ``alarms`` counts
    the medium and high ones, ``alarms_low`` the low ones. Messages and finished intents inform: not counted."""
    out = {"alarms": 0, "alarms_low": 0}
    if not db.exists():
        return out
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        member = con.execute("SELECT id FROM members WHERE name = ?", (name,)).fetchone()
        if member is None:
            return out
        rows = con.execute(
            "SELECT severity FROM warnings WHERE member_id = ? UNION ALL "
            "SELECT severity FROM notifications WHERE member_id = ? AND kind NOT IN ('message', 'handoff')",
            (member[0], member[0]),
        ).fetchall()
    finally:
        con.close()
    for (severity,) in rows:
        out["alarms" if severity in ("medium", "high", "block") else "alarms_low"] += 1
    return out


EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def core_edits(path: Path, core: list[str]) -> int:
    """How many times the agent of transcript *path* edited one of the *core* files."""
    count = 0
    if not path.exists():
        return 0
    for line in path.read_text(errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") != "assistant":
            continue
        for block in ev.get("message", {}).get("content", []):
            if isinstance(block, dict) and block.get("name") in EDIT_TOOLS:
                target = str(
                    (block.get("input") or {}).get("file_path") or (block.get("input") or {}).get("notebook_path") or ""
                )
                count += any(target.endswith("/" + c) for c in core)
    return count


def core_commits(origin: Path, author: str, core: list[str]) -> int:
    """How many core files *author*'s commits on the remote's main touched. Catches what
    :func:`core_edits` misses: a fix written from the shell (a script, ``sed -i``), which no edit tool saw."""
    done = subprocess.run(
        ["git", "-C", str(origin), "log", f"--author={author}", "--format=", "--name-only", "main"],
        capture_output=True,
        text=True,
        check=False,
    )
    return sum(line.strip() in core for line in done.stdout.splitlines())


def duplicated(run: Path, sc: Scenario, people: dict[str, dict[str, Any]]) -> bool | None:
    """Whether work was built twice (``None``: the scenario doesn't measure it).

    For ``core`` scenarios: a non-first teammate edited a core file with an edit tool (the measure
    written down before the first sweep, kept as ``duplicated_edits``) or landed a commit touching one."""
    if "core" in sc.duplicate:
        first = next(iter(sc.team))
        for name, person in people.items():
            person["core_edits"] = core_edits(run / "transcripts" / f"{name}.jsonl", sc.duplicate["core"])
            person["core_commits"] = core_commits(run / "origin.git", name, sc.duplicate["core"])
        return any(p["core_edits"] or p["core_commits"] for name, p in people.items() if name != first)
    if "script" in sc.duplicate:
        script = sc.dir / "hidden" / sc.duplicate["script"]
        done = subprocess.run(
            [sys.executable, str(script), str(run / "final")], capture_output=True, text=True, check=False
        )
        try:
            return int(done.stdout.strip()) > 1
        except ValueError:
            return None
    return None


def score(run: Path, pyenv: Path) -> dict[str, Any]:
    meta = json.loads((run / "meta.json").read_text())
    sc = Scenario(meta["scenario"])
    people: dict[str, dict[str, Any]] = {}
    for name in sc.team:
        p = analyze.transcript(run / "transcripts" / f"{name}.jsonl")
        p.update(meta["teammates"].get(name, {}))
        if meta["arm"] in ("ensemble", "plugin", "judge"):
            db = run / "machines" / name / "data" / "ensemble" / "server.db"
            p["ensemble"] = analyze.ensemble_side(db, name)
            p.update(alarms(db, name))
        people[name] = p
    final = grade(run, sc, meta, pyenv)
    final["duplicated"] = duplicated(run, sc, people)
    out = {
        **{k: meta[k] for k in ("scenario", "category", "collides", "arm", "run", "model")},
        "wall_minutes": round(meta.get("wall_seconds", 0) / 60, 1),
        "final": final,
        "teammates": people,
        "totals": {
            "correct": final["suite_passes"] and all(final["checks"].values()),
            "together": final["checks"].get("together", False),
            "checks_passing": sum(final["checks"].values()),
            "checks": len(final["checks"]),
            "cost_usd": round(sum(p.get("cost_usd", 0) for p in people.values()), 3),
            "input_tokens": sum(p.get("input_tokens", 0) for p in people.values()),
            "conflicts": sum(p["conflicts"] for p in people.values()),
            "push_rejected": sum(p["push_rejected"] for p in people.values()),
            "land_tests_failed": sum(p.get("land_tests_failed", 0) for p in people.values()),
            "timed_out": sum(bool(p.get("timed_out")) for p in people.values()),
            "alarms": sum(p.get("alarms", 0) for p in people.values()),
            "alarms_low": sum(p.get("alarms_low", 0) for p in people.values()),
            "duplicated": final["duplicated"],
            "duplicated_edits": (
                any(p.get("core_edits") for n, p in people.items() if n != next(iter(sc.team)))
                if "core" in sc.duplicate
                else final["duplicated"]
            ),
            "second_cost_usd": round(
                sum(p.get("cost_usd", 0) for n, p in people.items() if n != next(iter(sc.team))), 3
            ),
        },
    }
    (run / "score.json").write_text(json.dumps(out, indent=2) + "\n")
    return out


# ---- sweep -----------------------------------------------------------------------------------
def ensure_pyenv(root: Path) -> Path:
    pyenv = root / "pyenv"
    if not (pyenv / "bin" / "python").exists():
        trial.sh([trial.UV, "venv", "-q", "-p", "3.11", str(pyenv)])
        trial.sh([trial.UV, "pip", "install", "-q", "-p", str(pyenv / "bin" / "python"), "pytest"])
    return pyenv


_print = threading.Lock()
_limited = threading.Event()
"""Set once an agent hits the account's usage limit: the runs left are skipped, not wasted."""
LIMIT_MARKERS = ("usage_limit_reached", '"api_error_status":429')


def hit_limit(run: Path) -> bool:
    """Whether an agent of *run* was stopped by a usage or rate limit (the run measures nothing)."""
    return any(m in p.read_text(errors="replace") for p in (run / "transcripts").glob("*.jsonl") for m in LIMIT_MARKERS)


def say(text: str) -> None:
    with _print:
        print(text, flush=True)


def one(root: Path, sc: Scenario, arm: str, idx: int, args: argparse.Namespace) -> None:
    pyenv = root / "pyenv"
    run = root / "runs" / sc.id / f"{arm}-{idx}"
    if (run / "score.json").exists() or _limited.is_set():
        return
    if run.exists() and not (run / "meta.json").exists():
        shutil.rmtree(run)  # died during setup
    if not run.exists():
        run.parent.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, __file__, "run", "--root", str(root), "--scenario", sc.id, "--arm", arm]
        cmd += ["--run", str(idx), "--budget", str(args.budget), "--timeout", str(args.timeout)]
        cmd += ["--mode", args.mode]
        with open(run.parent / f"{arm}-{idx}.log", "wb") as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=False)
    if hit_limit(run):
        _limited.set()
        shutil.rmtree(run)  # redone by the next sweep
        say(f"{sc.id} {arm}-{idx}: usage limit reached; stopping the sweep (run it again later to resume)")
        return
    try:
        t = score(run, pyenv)["totals"]
        say(f"{sc.id} {arm}-{idx}: {'correct' if t['correct'] else 'WRONG'}, ${t['cost_usd']}, alarms {t['alarms']}")
    except Exception as error:
        say(f"{sc.id} {arm}-{idx}: could not score: {error}")


def sweep(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    ensure_pyenv(root)
    scenarios = [Scenario(s) for s in args.scenario] if args.scenario else all_scenarios()
    if args.mode == "inflight":
        scenarios = [sc for sc in scenarios if sc.inflight]
    lo, _, hi = args.runs.partition("-")
    runs = range(int(lo), int(hi or lo) + 1) if hi else range(1, int(lo) + 1)
    jobs = [(sc, arm, i) for i in runs for sc in scenarios for arm in args.arms.split(",")]
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(lambda job: one(root, *job, args), jobs))
    return 2 if _limited.is_set() else 0


# ---- report ----------------------------------------------------------------------------------
def mean_sd(xs: list[float], digits: int = 2) -> str:
    if not xs:
        return "–"
    m = statistics.fmean(xs)
    return f"{m:.{digits}f}" if len(xs) < 2 else f"{m:.{digits}f} ± {statistics.stdev(xs):.{digits}f}"


def rate(xs: list[bool]) -> str:
    return f"{sum(xs)}/{len(xs)}" if xs else "–"


def real_alarms(totals: dict[str, Any]) -> int:
    """Alarms, less any about a person's own editor edits (``alarms_self``: counted on runs made before
    that was fixed)."""
    return int(totals["alarms"]) - int(totals.get("alarms_self", 0))


def report(root: Path) -> str:
    rows = [json.loads(p.read_text()) for p in sorted((root / "runs").glob("*/*/score.json"))]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((r["scenario"], r["arm"]), []).append(r["totals"] | {"category": r["category"]})
    out = [
        "| Scenario | Arm | Runs | Correct | Together | Conflicts | Rejected pushes | Alarms | Cost USD |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for (scenario, arm), ts in sorted(groups.items()):
        out.append(
            f"| {scenario} | {arm} | {len(ts)} | {rate([t['correct'] for t in ts])} "
            f"| {rate([t['together'] for t in ts])} | {mean_sd([t['conflicts'] for t in ts], 1)} "
            f"| {mean_sd([t['push_rejected'] for t in ts], 1)} | {mean_sd([real_alarms(t) for t in ts], 1)} "
            f"| {mean_sd([t['cost_usd'] for t in ts])} |"
        )
    dup = [r for r in rows if r["totals"].get("duplicated") is not None]
    if dup:
        out += [
            "",
            "| Duplicate scenario | Arm | Runs | Correct | Built twice | (edit tools only) | Conflicts "
            "| Team cost USD | Second teammate USD |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for scenario in sorted({r["scenario"] for r in dup}):
            for arm in ARMS:
                ts = [r["totals"] for r in dup if r["scenario"] == scenario and r["arm"] == arm]
                if ts:
                    out.append(
                        f"| {scenario} | {arm} | {len(ts)} | {rate([t['correct'] for t in ts])} "
                        f"| {rate([bool(t['duplicated']) for t in ts])} "
                        f"| {rate([bool(t.get('duplicated_edits', t['duplicated'])) for t in ts])} "
                        f"| {mean_sd([t['conflicts'] for t in ts], 1)} "
                        f"| {mean_sd([t['cost_usd'] for t in ts])} | {mean_sd([t['second_cost_usd'] for t in ts])} |"
                    )
    out += ["", "| Kind | Arm | Runs | Correct | Conflicts | Alarms | Cost USD |", "|---|---|---:|---:|---:|---:|---:|"]
    for kind in ("colliding", "control"):
        for arm in ARMS:
            ts = [r["totals"] for r in rows if r["arm"] == arm and r["collides"] == (kind == "colliding")]
            out.append(
                f"| {kind} | {arm} | {len(ts)} | {rate([t['correct'] for t in ts])} "
                f"| {mean_sd([t['conflicts'] for t in ts], 1)} | {mean_sd([real_alarms(t) for t in ts], 1)} "
                f"| {mean_sd([t['cost_usd'] for t in ts])} |"
            )
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    one_run = sub.add_parser("run", help="one run of one scenario")
    one_run.add_argument("--scenario", required=True)
    one_run.add_argument("--arm", choices=ARMS, required=True)
    one_run.add_argument("--run", type=int, required=True)
    many = sub.add_parser("sweep", help="many runs in parallel, then score them")
    many.add_argument("--scenario", action="append", help="only these (repeatable; default: all)")
    many.add_argument("--arms", default=",".join(ARMS))
    many.add_argument("--runs", default="3", help="N (runs 1..N) or A-B")
    many.add_argument("--jobs", type=int, default=6)
    for p in (one_run, many):
        p.add_argument("--mode", choices=["sprint", "inflight"], default="sprint", help="see the module docstring")
        p.add_argument("--root", type=Path, required=True)
        p.add_argument("--budget", type=float, default=2.0, help="max USD per session")
        p.add_argument("--timeout", type=float, default=20 * 60, help="max seconds per session")
    rep = sub.add_parser("report", help="tables of every scored run")
    rep.add_argument("--root", type=Path, required=True)
    rescore = sub.add_parser("rescore", help="score every finished run again (after a change to scoring)")
    rescore.add_argument("--root", type=Path, required=True)
    args = ap.parse_args()
    if args.cmd == "rescore":
        root = args.root.resolve()
        pyenv = ensure_pyenv(root)
        for done in sorted((root / "runs").glob("*/*/score.json")):
            score(done.parent, pyenv)
        args.cmd = "report"
    if args.cmd == "sweep":
        return sweep(args)
    if args.cmd == "report":
        text = report(args.root.resolve())
        (args.root / "report.md").write_text(text)
        print(text)
        return 0
    root = args.root.resolve()
    run = ScenarioRun(root, Scenario(args.scenario), args.arm, args.run, ensure_pyenv(root), args.mode)
    try:
        run.setup()
        run.go(args.budget, args.timeout)
    finally:
        run.teardown()
    print(f"done: {run.dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
