"""Score dogfood trial runs: did every change land and pass, what did it cost, and what did Ensemble say?

For each run folder: checks out ``origin/main`` into a fresh virtualenv and runs each task's hidden
acceptance tests and the full suite there; reads each teammate's transcript (cost, tokens, turns, time,
rebase conflicts met, Ensemble tools used); and, in the git sync arm, reads each machine's local
server (warnings shown before edits, warning notifications, and how the agents rated them). Headless
transcripts don't carry what hooks add mid-session, so that comes from each machine's database.

    python evals/dogfood_trial/analyze.py RUN [RUN ...]
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
UV = os.environ.get("TRIAL_UV") or shutil.which("uv") or "uv"
BROKEN = re.compile(r"\bE\s+(?:ImportError: cannot import name|AttributeError: module '[\w.]+' has no attribute)")
"""A test run that failed because a name it imports is gone: how a teammate's contract change shows up."""


def trial_dir(run: Path) -> Path:
    meta = json.loads((run / "meta.json").read_text())
    return (HERE / meta.get("trial", ".")).resolve()


def task_of(run: Path) -> dict[str, str]:
    """Teammate → task letter (the first letter of the task file's name)."""
    team = json.loads((trial_dir(run) / "team.json").read_text())
    return {name: spec["task"][0] for name, spec in team.items()}


# `ensemble land` says these itself (its own wording, not git's)
LAND_CONFLICT = re.compile(r"Rebasing on [\w./-]+ conflicts in")
LAND_TESTS_FAILED = "Fix them (your branch is already rebased)"
SYNC = re.compile(r"git pull|ensemble land|git rebase (?!--)")
LANDED = re.compile(r"Landed \d+ commits? on")


def sh(cmd: list[str], cwd: Path | None = None, timeout: float = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)


def transcript(path: Path) -> dict[str, Any]:
    out: dict[str, Any] = {
        "conflicts": 0,
        "push_rejected": 0,
        "broken_by_teammate": 0,
        "land_tests_failed": 0,
        "landed": 0,
        "ensemble_tools": {},
    }
    if not path.exists():
        return out
    stop_seen = False  # a conflict stop already counted for the current sync attempt
    for line in path.read_text(errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get("type")
        if kind == "assistant":
            for block in ev.get("message", {}).get("content", []):
                name = block.get("name", "") if isinstance(block, dict) else ""
                if name.startswith("mcp__ensemble__"):
                    tool = name.removeprefix("mcp__ensemble__")
                    out["ensemble_tools"][tool] = out["ensemble_tools"].get(tool, 0) + 1
                command = str((block.get("input") or {}).get("command", "")) if isinstance(block, dict) else ""
                if "rebase --continue" in command:
                    # output piped through `tail` can hide the stop itself: a continue means one happened
                    # (counted once per attempt to sync: agents retry a continue that was refused). Checked
                    # before SYNC: `git rebase --continue && ensemble land` goes on with the same attempt
                    # (it was counted as a new one, doubling the Ensemble arm's conflicts, 2026-12-24)
                    out["conflicts"] += not stop_seen
                    stop_seen = True
                elif SYNC.search(command):
                    stop_seen = False
        elif kind == "user":
            text = json.dumps(ev.get("message", {}).get("content", ""))
            stops = text.count("CONFLICT (") + len(LAND_CONFLICT.findall(text))
            out["conflicts"] += stops
            stop_seen = stop_seen or stops > 0
            out["land_tests_failed"] += text.count(LAND_TESTS_FAILED)
            out["landed"] += len(LANDED.findall(text))
            out["push_rejected"] += text.count("[rejected]")
            out["broken_by_teammate"] += bool(BROKEN.search(text.replace("\\n", "\n")))
        elif kind == "result":
            # a session that waits on background commands reports one result per stretch of work: the
            # cost is a running total, the rest is per stretch
            usage = ev.get("usage") or {}
            out["cost_usd"] = round(max(out.get("cost_usd", 0), float(ev.get("total_cost_usd") or 0)), 3)
            out["input_tokens"] = out.get("input_tokens", 0) + sum(
                int(usage.get(k) or 0)
                for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
            )
            out["output_tokens"] = out.get("output_tokens", 0) + int(usage.get("output_tokens") or 0)
            out["turns"] = out.get("turns", 0) + int(ev.get("num_turns") or 0)
            out["minutes"] = round(out.get("minutes", 0) + float(ev.get("duration_ms") or 0) / 60000, 1)
            out["error"] = bool(ev.get("is_error"))
    return out


def ensemble_side(db: Path, name: str) -> dict[str, Any]:
    """What this machine's Ensemble told its agent, and how the agent rated it."""
    if not db.exists():
        return {}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    member = con.execute("SELECT id FROM members WHERE name = ?", (name,)).fetchone()
    if member is None:
        return {}
    mid = member["id"]
    warnings = [
        dict(r) for r in con.execute("SELECT kind, severity, about, path FROM warnings WHERE member_id = ?", (mid,))
    ]
    notes = con.execute(
        "SELECT kind, COUNT(*) AS n FROM notifications WHERE member_id = ? GROUP BY kind", (mid,)
    ).fetchall()
    rated = [dict(r) for r in con.execute("SELECT ref, kind, useful, reason FROM feedback WHERE member_id = ?", (mid,))]
    teammates = [r["name"] for r in con.execute("SELECT name FROM members WHERE name != ?", (name,))]
    con.close()
    return {
        "warnings_before_edits": warnings,
        "notifications": {r["kind"]: r["n"] for r in notes},
        "ratings": rated,
        "teammates_seen": sorted(teammates),
    }


def final(run: Path) -> dict[str, Any]:
    """origin/main checked out fresh: each task's hidden tests, and the whole suite."""
    work = run / "final"
    if work.exists():
        shutil.rmtree(work)
    sh(["git", "clone", "-q", str(run / "origin.git"), str(work / "repo")])
    meta = json.loads((run / "meta.json").read_text())
    log = sh(["git", "log", "--format=%an", f"{meta['base']}..main"], cwd=work / "repo").stdout.split()
    venv = work / "venv"
    sh([UV, "venv", "-q", "-p", "3.11", str(venv)])
    sh([UV, "pip", "install", "-q", "-p", str(venv / "bin" / "python"), "-e", f"{work / 'repo'}[dev]"])
    py = str(venv / "bin" / "python")
    tasks = {}
    for task in sorted(set(task_of(run).values())):
        test = trial_dir(run) / "hidden_tests" / f"test_{task}.py"
        res = sh([py, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(test)])
        tasks[task] = res.returncode == 0
    suite = sh([py, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"], cwd=work / "repo")
    return {
        "commits": {n: log.count(n) for n in sorted(set(log))},
        "hidden_tests": tasks,
        "suite_passes": suite.returncode == 0,
        "suite_tail": suite.stdout.strip().splitlines()[-1:] if suite.stdout else [],
    }


def score(run: Path) -> dict[str, Any]:
    meta = json.loads((run / "meta.json").read_text())
    people = {}
    for name in task_of(run):
        people[name] = transcript(run / "transcripts" / f"{name}.jsonl")
        people[name].update(meta["teammates"].get(name, {}))
        db = run / "machines" / name / "data" / "ensemble" / "server.db"
        if meta["arm"] in ("gitsync", "land"):
            people[name]["ensemble"] = ensemble_side(db, name)
    out = {"arm": meta["arm"], "run": meta["run"], "wall_minutes": round(meta.get("wall_seconds", 0) / 60, 1)}
    out["final"] = final(run)
    out["teammates"] = people
    out["totals"] = {
        "cost_usd": round(sum(p.get("cost_usd", 0) for p in people.values()), 2),
        "input_tokens": sum(p.get("input_tokens", 0) for p in people.values()),
        "conflicts": sum(p["conflicts"] for p in people.values()),
        "push_rejected": sum(p["push_rejected"] for p in people.values()),
        "tasks_passing": sum(out["final"]["hidden_tests"].values()),
        "tasks": len(out["final"]["hidden_tests"]),
        "test_runs_broken_by_teammate": sum(p["broken_by_teammate"] for p in people.values()),
        "land_tests_failed": sum(p.get("land_tests_failed", 0) for p in people.values()),
        "landed": sum(p.get("landed", 0) for p in people.values()),
    }
    (run / "score.json").write_text(json.dumps(out, indent=2) + "\n")
    return out


def main(argv: list[str]) -> int:
    rows = [score(Path(r)) for r in argv]
    print(
        "| Run | Tasks passing | Suite | Rebase conflicts | Rejected pushes | Broken test runs | Cost USD "
        "| Input tokens | Wall min | Stopped by land's tests | Landed by land |"
    )
    print("|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in rows:
        t = r["totals"]
        print(
            f"| {r['arm']}-{r['run']} | {t['tasks_passing']}/{t['tasks']} "
            f"| {'pass' if r['final']['suite_passes'] else 'FAIL'} | {t['conflicts']} | {t['push_rejected']} "
            f"| {t['test_runs_broken_by_teammate']} | {t['cost_usd']} | {t['input_tokens']:,} "
            f"| {r['wall_minutes']} | {t.get('land_tests_failed', 0)} | {t.get('landed', 0)} |"
        )
    for r in rows:
        if r["arm"] not in ("gitsync", "land"):
            continue
        print(f"\n{r['arm']}-{r['run']}:")
        for name, p in r["teammates"].items():
            e = p.get("ensemble", {})
            ratings = ", ".join(f"{x['ref']}={'useful' if x['useful'] else 'not useful'}" for x in e.get("ratings", []))
            print(
                f"  {name}: saw {e.get('teammates_seen')}, {len(e.get('warnings_before_edits', []))} warnings before "
                f"edits, notifications {e.get('notifications')}, tools {p['ensemble_tools']}, ratings [{ratings}]"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
