"""The shared git remote down, refusing, or hanging: `land` and git sync stop with a clear message soon,
never a traceback or a wait until some timeout kills them; and they leave the user's own ssh setup alone."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ensemble.daemon import gitsync
from support.faults import FaultyProxy

sys.path.insert(0, str(Path(__file__).parents[1] / "integration"))
import test_land
from test_land import OK, _commit, _git

clone, remote = test_land.clone, test_land.remote  # its fixtures, used here too


@pytest.mark.parametrize("mode", ["refuse", "blackhole", "drip", "http503"])
def test_land_against_a_broken_remote_stops_soon_and_says_why(clone, tmp_path, mode):
    alice = clone("alice")
    _commit(alice, "return sum(items)", "return sum(items, 0)", "totals start at 0")
    proxy = FaultyProxy(1)
    proxy.mode = mode
    _git(alice, "remote", "set-url", "origin", f"{proxy.url}/origin.git")
    env = {
        **os.environ,
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "GIT_HTTP_LOW_SPEED_TIME": "3",  # the stall limit, shortened from 30 s for the test
    }
    start = time.monotonic()
    try:
        run = subprocess.run(
            [sys.executable, "-m", "ensemble", "land", "--test", OK],
            cwd=alice, env=env, capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
    finally:
        proxy.close()
    took = time.monotonic() - start
    assert run.returncode != 0
    assert "Traceback" not in run.stderr, run.stderr
    assert "failed" in run.stderr or "no answer" in run.stderr, run.stderr
    assert took < 20, f"{mode}: {took:.0f}s"


def test_a_stalled_transfer_has_a_limit_by_default():
    env = gitsync.network_env(".", batch=True)
    assert int(env["GIT_HTTP_LOW_SPEED_TIME"]) <= 60
    assert int(env["GIT_HTTP_LOW_SPEED_LIMIT"]) > 0
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_background_ssh_never_prompts_and_gives_up_on_a_silent_server(tmp_path, monkeypatch):
    for var in ("GIT_SSH_COMMAND", "GIT_SSH"):
        monkeypatch.delenv(var, raising=False)
    _git(tmp_path, "init", "-q")
    background = gitsync.network_env(str(tmp_path), batch=True)["GIT_SSH_COMMAND"]
    by_hand = gitsync.network_env(str(tmp_path), batch=False)["GIT_SSH_COMMAND"]
    assert "BatchMode=yes" in background
    assert "BatchMode" not in by_hand  # `land` run by a person may ask for a key's passphrase
    for command in (background, by_hand):
        assert "ConnectTimeout=" in command
        assert "ServerAliveInterval=" in command


@pytest.mark.parametrize("setup", ["core.sshCommand", "GIT_SSH_COMMAND", "GIT_SSH"])
def test_the_users_own_ssh_setup_is_left_alone(tmp_path, monkeypatch, setup):
    """Overriding it would drop the key or wrapper they chose, and git sync would fail for them alone."""
    for var in ("GIT_SSH_COMMAND", "GIT_SSH"):
        monkeypatch.delenv(var, raising=False)
    _git(tmp_path, "init", "-q")
    mine = "ssh -i ~/.ssh/id_work -o IdentitiesOnly=yes"
    if setup == "core.sshCommand":
        _git(tmp_path, "config", "core.sshCommand", mine)
        assert "GIT_SSH_COMMAND" not in gitsync.network_env(str(tmp_path), batch=True)
    else:
        monkeypatch.setenv(setup, mine)
        assert gitsync.network_env(str(tmp_path), batch=True)[setup] == mine
        if setup == "GIT_SSH":
            assert "GIT_SSH_COMMAND" not in gitsync.network_env(str(tmp_path), batch=True)


def test_git_sync_against_a_hanging_remote_reports_a_problem_and_returns(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q")
    proxy = FaultyProxy(1)
    proxy.mode = "blackhole"
    _git(tmp_path, "remote", "add", "origin", f"{proxy.url}/origin.git")
    monkeypatch.setenv("GIT_HTTP_LOW_SPEED_TIME", "2")
    transport = gitsync.Transport(str(tmp_path))
    start = time.monotonic()
    try:
        with pytest.raises(gitsync.SyncError):
            transport.fetch()
    finally:
        proxy.close()
    assert time.monotonic() - start < 15
    assert subprocess.run(["git", "status"], cwd=tmp_path, capture_output=True, check=False).returncode == 0
