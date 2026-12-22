"""Hook latency in a big repository. Hooks run before and after every tool call, so they have a budget;
nothing in them may grow with the size of the repository. 5,000 files by default, 100,000 with
``ENSEMBLE_TEST_BIG=1`` (CI runs both)."""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ensemble.daemon import gitstate
from ensemble.daemon.server import ACTIVE_INTERVAL, IDLE_INTERVAL, MAX_WATCH_SHARE, watch_interval
from support.live_team import ENV_VARS, HAS_GIT, make_team, running_server

pytestmark = pytest.mark.skipif(not HAS_GIT, reason="git not installed")

BIG = os.environ.get("ENSEMBLE_TEST_BIG") == "1"
DIRS, PER_DIR, FLAT = (1000, 100, 5000) if BIG else (45, 100, 500)
BUDGET = {"pre-tool-use": 0.5, "post-tool-use": 0.5, "user-prompt-submit": 0.6, "stop": 0.5}
"""Median seconds per hook, process start included (about 0.07 s on a laptop)."""
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _fill(repo: Path) -> int:
    for d in range(DIRS):
        folder = repo / "pkg" / f"m{d:04d}"
        folder.mkdir(parents=True, exist_ok=True)
        for f in range(PER_DIR):
            (folder / f"f{f:03d}.py").write_text(
                f"from pkg.m{(d + 1) % DIRS:04d} import f{f:03d}\n\n\ndef fn_{f}(x):\n    return x + {f}\n"
            )
    flat = repo / "gosvc"  # one folder with thousands of siblings: Go reads its package's files
    flat.mkdir()
    for f in range(FLAT):
        (flat / f"h{f:04d}.go").write_text(f"package gosvc\n\nfunc H{f}(x int) int {{ return x + {f} }}\n")
    env = {**os.environ, **GIT_ENV}
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, env=env)
    subprocess.run(["git", "commit", "-qm", "big"], cwd=repo, check=True, env=env)
    return DIRS * PER_DIR + FLAT


@pytest.fixture
def team(tmp_path, monkeypatch, capsys):
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    with running_server(tmp_path / "db.sqlite") as url:
        alice, _, _ = make_team(url, tmp_path, monkeypatch, capsys)
        _fill(alice.repo)
        alice.activate()
        yield alice


def _hook(repo: Path, event: str, payload: dict) -> float:
    body = {"session_id": "big-1", "cwd": str(repo), "hook_event_name": event, **payload}
    start = time.perf_counter()
    run = subprocess.run(
        [sys.executable, "-m", "ensemble", "hook", event], input=json.dumps(body), capture_output=True, text=True,
        cwd=repo, check=False,
    )  # fmt: skip
    took = time.perf_counter() - start
    assert run.returncode == 0, run.stderr
    return took


def test_hooks_stay_within_budget_in_a_big_repository(team):
    repo = team.repo
    _hook(repo, "session-start", {"source": "startup"})
    times: dict[str, list[float]] = {event: [] for event in BUDGET}
    for rel in ("pkg/m0010/f010.py", f"gosvc/h{FLAT // 2:04d}.go"):
        path = repo / rel
        old = path.read_text().splitlines()[-1]
        edit = {"file_path": str(path), "old_string": old, "new_string": old.replace("+", "-")}
        for _ in range(5):
            times["pre-tool-use"].append(_hook(repo, "pre-tool-use", {"tool_name": "Edit", "tool_input": edit}))
            response = {"filePath": str(path), "success": True}
            post = {"tool_name": "Edit", "tool_input": edit, "tool_response": response}
            times["post-tool-use"].append(_hook(repo, "post-tool-use", post))
    for _ in range(3):
        times["user-prompt-submit"].append(_hook(repo, "user-prompt-submit", {"prompt": "refactor the gosvc handlers"}))
        times["stop"].append(_hook(repo, "stop", {}))
    for event, took in times.items():
        assert statistics.median(took) < BUDGET[event], f"{event}: {sorted(took)}"
        assert max(took) < 2 * BUDGET[event], f"{event}: {sorted(took)}"
    edits = team.client().request("GET", team.client()._p("/events"), params={"limit": 200})
    assert sum(1 for e in edits if e.get("type") == "edit") >= 10, "the hooks did their work, not just exit"


def test_the_daemons_scan_of_a_big_repository_is_bounded(team):
    git = gitstate.Git(str(team.repo))
    start = time.perf_counter()
    git.status_paths()
    status = time.perf_counter() - start
    start = time.perf_counter()
    gitstate.working_set(git).report("host", str(team.repo))
    report = time.perf_counter() - start
    assert status < 2.0, status
    assert report < 5.0, report
    # and its scans space out so they take at most a tenth of a core however slow they are
    for scan in (0.01, status, 0.5, 3.0):
        wait = watch_interval(True, scan)
        assert wait >= ACTIVE_INTERVAL
        assert scan / (scan + wait) <= MAX_WATCH_SHARE + 1e-9
    assert watch_interval(False, 0.01) == IDLE_INTERVAL
