"""Hooks against a server that fails the ways real ones do: refused, reset, hanging, dripping, erroring,
answering with HTML or 50 MB. Each hook exits 0, shows the agent nothing, and returns within its budget;
an outage that costs time is paid once, not on every tool call; and a server that comes back is used."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from ensemble.client import api
from ensemble.integrations.claude_code import hooks
from support.faults import faulty_proxy
from support.live_team import ENV_VARS, HAS_GIT, Member, make_team, running_server

pytestmark = pytest.mark.skipif(not HAS_GIT, reason="git not installed")

EVENTS = ("session-start", "user-prompt-submit", "pre-tool-use", "post-tool-use", "stop", "session-end")
INSTANT = ("refuse", "reset", "http500", "http503", "garbage", "html", "huge")
HANGING = ("blackhole", "truncated", "drip")
SLACK = 1.0
"""Seconds a hook may take beyond its HTTP timeout (process work, git, the test machine)."""


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def setup(tmp_path, monkeypatch, capsys):
    with running_server(tmp_path / "db.sqlite") as url, faulty_proxy(url) as proxy:
        alice, bob, _ = make_team(proxy.url, tmp_path, monkeypatch, capsys)
        bob.hook("session-start", payload(bob, "session-start"))
        bob.edit("src/billing.py", "rate = 0.2", "rate = 0.25")  # gives alice a warning to fetch
        alice.hook("session-start", payload(alice, "session-start"))
        yield proxy, alice, bob


def payload(member: Member, event: str) -> dict[str, Any]:
    path = member.repo / "src" / "billing.py"
    edit = {"file_path": str(path), "old_string": "rate = 0.2", "new_string": "rate = 0.3", "replace_all": False}
    return {
        "session-start": {"source": "startup"},
        "user-prompt-submit": {"prompt": "Change the tax rate in billing to 0.3 for the EU"},
        "pre-tool-use": {"tool_name": "Edit", "tool_input": edit, "tool_use_id": "t1"},
        "post-tool-use": {
            "tool_name": "Edit",
            "tool_input": edit,
            "tool_response": {"filePath": str(path), "success": True},
        },
        "stop": {"stop_hook_active": False},
        "session-end": {"reason": "exit"},
    }[event]


def budget(event: str) -> float:
    return hooks.TIMEOUTS.get(event, hooks.DEFAULT_TIMEOUT) + SLACK  # type: ignore[call-overload]


def timed(member: Member, event: str) -> tuple[Any, float]:
    start = time.perf_counter()
    out = member.hook(event, payload(member, event))
    return out, time.perf_counter() - start


def forget_outages(member: Member) -> None:
    for down in (member.home / "ensemble").glob("down-*"):
        down.unlink()


@pytest.mark.parametrize("mode", INSTANT)
def test_a_failing_server_costs_nothing_and_shows_nothing(setup, mode):
    proxy, alice, _ = setup
    proxy.mode = mode
    for event in EVENTS:
        out, took = timed(alice, event)
        assert out is None, f"{mode}/{event} showed the agent {out}"
        assert took < SLACK, f"{mode}/{event} took {took:.2f}s"


@pytest.mark.parametrize("mode", HANGING)
@pytest.mark.parametrize("event", ["pre-tool-use", "session-start"])  # the tightest budget, and the longest
def test_a_hanging_server_holds_a_hook_no_longer_than_its_budget(setup, mode, event):
    """drip sends a byte every half second, so no single read ever times out: only an overall deadline stops it."""
    proxy, alice, _ = setup
    proxy.mode = mode
    out, took = timed(alice, event)
    assert out is None
    assert took < budget(event), f"{mode}/{event} took {took:.2f}s, budget {budget(event):.1f}s"


@pytest.mark.parametrize("mode", HANGING)
def test_an_outage_is_paid_once_not_on_every_tool_call(setup, mode):
    proxy, alice, _ = setup
    proxy.mode = mode
    _, first = timed(alice, "pre-tool-use")
    assert first >= hooks.TIMEOUTS["pre-tool-use"] - 0.2  # it did wait, once
    before = proxy.connections
    took = [timed(alice, event)[1] for event in EVENTS * 5]  # a busy half-minute of tool calls
    assert max(took) < 0.5, took
    assert proxy.connections == before, "hooks kept knocking on a server that had just hung"


def test_the_server_is_used_again_when_the_outage_window_ends(setup):
    proxy, alice, _bob = setup
    proxy.mode = "blackhole"
    timed(alice, "user-prompt-submit")
    proxy.mode = "pass"
    assert timed(alice, "user-prompt-submit")[0] is None  # still inside the window: skipped
    (down,) = (alice.home / "ensemble").glob("down-*")
    old = time.time() - api.OUTAGE_SECONDS - 1
    os.utime(down, (old, old))
    pre, post = alice.edit("src/billing.py", "return amount * rate", "return round(amount * rate, 2)")
    assert "bob" in str(pre) + str(post), "back online, alice should hear about bob's edit again"
    assert not down.exists(), "a success forgets the outage"


def test_a_refused_connection_is_not_remembered(setup):
    """A restarted server must be used at once: only failures that cost time open the window."""
    proxy, alice, _ = setup
    proxy.mode = "refuse"
    timed(alice, "pre-tool-use")
    assert not list((alice.home / "ensemble").glob("down-*"))


@pytest.mark.parametrize("mode", ["refuse", "blackhole", "drip", "http503", "html"])
def test_fail_closed_mode_blocks_edits_under_every_failure(setup, mode, monkeypatch):
    proxy, alice, _ = setup
    monkeypatch.setenv("ENSEMBLE_FAIL_MODE", "closed")
    proxy.mode = mode
    for _ in range(2):  # the second time from the remembered outage
        out, took = timed(alice, "pre-tool-use")
        if mode == "html":
            assert out is None  # a 200 that isn't Ensemble: not "server down", so no block
            return
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert took < budget("pre-tool-use")


@pytest.mark.parametrize("mode", ["html", "garbage", "huge", "drip"])
def test_the_cli_reports_a_broken_server_in_one_line(setup, mode, tmp_path):
    proxy, alice, _ = setup
    proxy.mode = mode
    env = {
        **os.environ,
        "XDG_CONFIG_HOME": str(alice.home),
        "ENSEMBLE_CREDENTIALS": str(alice.home / "ensemble" / "credentials.json"),
    }
    command = [sys.executable, "-m", "ensemble", "status"]
    run = subprocess.run(command, cwd=alice.repo, env=env, capture_output=True, text=True, timeout=60, check=False)
    assert run.returncode != 0
    assert "Traceback" not in run.stderr, run.stderr
    assert len([line for line in run.stderr.splitlines() if line.strip()]) <= 2, run.stderr  # the error and the hint
    assert not any(ch in run.stderr for ch in "\x00\x1b\x07\r"), "the server's bytes reached the terminal"
    assert str(Path.home()) not in run.stderr
