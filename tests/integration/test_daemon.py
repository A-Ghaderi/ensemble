"""Live mode end to end: two teammates' daemons against a real server.

Each teammate's daemon runs in-process (``watch=False``: the test drives the watcher with a fake
clock), holds a real inbox stream and sends through a real outbox. The last test starts a real
detached daemon through the CLI.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from ensemble.client import load_config
from ensemble.daemon import control
from ensemble.daemon.runtime import SUPPORTED, Runtime
from ensemble.daemon.server import Daemon
from ensemble.daemon.watcher import DEBOUNCE
from support.live_team import BILLING, ENV_VARS, HAS_GIT, Member, make_team, running_server
from support.team import FakeClock

pytestmark = [
    pytest.mark.skipif(not SUPPORTED, reason="the daemon needs Unix sockets"),
    pytest.mark.skipif(not HAS_GIT, reason="git not installed"),
]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    with running_server(tmp_path_factory.mktemp("db") / "ensemble.db") as url:
        yield url


@pytest.fixture(autouse=True)
def live_env(monkeypatch) -> Iterator[str]:
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    # socket paths must stay short (macOS temp dirs are deep), so not under tmp_path
    runtime = tempfile.mkdtemp(prefix="ens-", dir="/tmp")
    monkeypatch.setenv("ENSEMBLE_RUNTIME_DIR", runtime)
    yield runtime
    shutil.rmtree(runtime, ignore_errors=True)


@pytest.fixture
def team(server, tmp_path, monkeypatch, capsys):
    return make_team(server, tmp_path, monkeypatch, capsys)


def wait_for(condition: Callable[[], Any], timeout: float = 5.0, what: str = "condition") -> float:
    """Poll until *condition* is truthy; returns the seconds it took."""
    started = time.monotonic()
    while not condition():
        if time.monotonic() - started > timeout:
            pytest.fail(f"timed out waiting for {what}")
        time.sleep(0.005)
    return time.monotonic() - started


class Running:
    def __init__(self, member: Member) -> None:
        member.activate()
        cfg = load_config(str(member.repo))
        self.member = member
        self.clock = FakeClock(10_000.0)
        self.daemon = Daemon(cfg, Runtime.for_root(str(member.repo)), clock=self.clock)
        self.daemon.start(watch=False)
        wait_for(lambda: self.daemon.inbox.live, what=f"{member.name}'s inbox")

    def settle(self) -> None:
        """Run the watcher past the debounce window and wait for the outbox to send everything."""
        self.daemon.tick()
        self.clock.advance(DEBOUNCE)
        self.daemon.tick()
        self.flush()

    def flush(self) -> None:
        wait_for(lambda: len(self.daemon.outbox) == 0, what="outbox")
        time.sleep(0.05)  # the task popped last may still be in flight

    def stop(self) -> None:
        self.daemon.shutdown()


@pytest.fixture
def daemons(team, monkeypatch) -> Iterator[tuple[Running, Running, Member, Member]]:
    alice, bob, _ = team
    monkeypatch.setenv("ENSEMBLE_DAEMON", "on")  # hooks talk to the daemons started here
    started: list[Running] = []
    try:
        a = Running(alice)
        started.append(a)
        b = Running(bob)
        started.append(b)
        yield a, b, alice, bob
    finally:
        for running in started:
            running.stop()


def context(out: dict | None) -> str:
    assert out is not None, "expected hook output"
    return out["hookSpecificOutput"]["additionalContext"]


def test_updates_reach_the_agent_on_its_next_tool_call_without_the_network(daemons):
    _, b, alice, bob = daemons
    assert bob.hook("session-start") is not None
    assert b.daemon.handle({"op": "hello"})["inbox_live"]

    alice.cli("msg", "bob", "I'm renaming compute_tax")
    took = wait_for(lambda: b.daemon.inbox.count() == 1, what="message in bob's mirror")
    assert took < 0.5, f"push took {took:.3f}s"

    # a tool that edits nothing: answered from the daemon's mirror (the quick path never imports the client)
    out = bob.hook("post-tool-use", {"tool_name": "Read", "tool_input": {"file_path": "x"}})
    assert "I'm renaming compute_tax" in context(out)
    assert bob.hook("post-tool-use", {"tool_name": "Read", "tool_input": {"file_path": "x"}}) is None  # once
    # ...and the server learns it was delivered, so no other path shows it again
    b.flush()
    assert bob.client().notifications() == []


def test_without_a_daemon_other_tools_stay_silent_and_prompts_fall_back_to_the_server(team):
    alice, bob, _ = team
    bob.hook("session-start")
    alice.cli("msg", "bob", "ping")
    assert bob.hook("post-tool-use", {"tool_name": "Bash", "tool_input": {"command": "ls"}}) is None
    assert "ping" in context(bob.hook("user-prompt-submit", {"prompt": "continue with the invoices"}))


def test_edits_outside_agents_are_recorded_once_and_hooked_edits_never_twice(daemons):
    a, _, alice, _ = daemons
    alice.hook("session-start")
    a.daemon.tick()  # baseline

    # alice edits in her editor: no hooks fire, the watcher reports it on her workspace session
    path = alice.repo / "src" / "billing.py"
    path.write_text(BILLING.replace("rate = 0.2", "rate = 0.25"))
    a.settle()
    edits = alice.client().file_history("src/billing.py")["recent_edits"]
    assert [(e["tool"], e["symbols"]) for e in edits] == [("editor", ["compute_tax"])]
    assert a.daemon.external_edits == 1

    # her agent edits through hooks: recorded by the hook, and the watcher stays silent
    alice.edit("src/billing.py", 'f"{total:.2f}"', 'f"{total:,.2f}"')
    a.settle()
    edits = alice.client().file_history("src/billing.py")["recent_edits"]
    assert sorted(e["tool"] for e in edits) == ["Edit", "editor"]
    assert a.daemon.external_edits == 1


def test_a_script_run_by_an_agent_mid_turn_is_that_agents_edit_not_an_outside_one(daemons):
    """Agents often change files with a script or ``sed`` instead of the Edit tool. While the agent is
    mid-turn such a change is its own: recorded on its session, and never reported back to it as an
    edit "outside your agent". Once its turn ends, changes are outside edits again."""
    a, _, alice, _ = daemons
    alice.hook("session-start")
    alice.hook("user-prompt-submit", {"prompt": "add a feature by script"})
    a.daemon.tick()  # baseline
    path = alice.repo / "src" / "billing.py"
    path.write_text(BILLING.replace("rate = 0.2", "rate = 0.25"))  # the agent's script
    a.settle()
    edits = alice.client().file_history("src/billing.py")["recent_edits"]
    assert [e["tool"] for e in edits] == ["shell"]
    notes = alice.client().notifications(mark_delivered=False)
    assert not [n for n in notes if "outside your agent" in n["title"]]

    alice.hook("stop", {"stop_hook_active": False})
    path.write_text(BILLING.replace("rate = 0.2", "rate = 0.3"))  # now the user, in an editor
    a.settle()
    edits = alice.client().file_history("src/billing.py")["recent_edits"]
    assert sorted(e["tool"] for e in edits) == ["editor", "shell"]


def test_merge_risk_is_predicted_both_ways_and_interrupts_a_finishing_agent(daemons, capsys):
    a, b, alice, bob = daemons
    bob.hook("session-start")
    # both change the same line of compute_tax, uncommitted, in their own clones
    (alice.repo / "src" / "billing.py").write_text(BILLING.replace("rate = 0.2", "rate = 0.21"))
    (bob.repo / "src" / "billing.py").write_text(BILLING.replace("rate = 0.2", "rate = 0.19"))
    a.daemon.tick()
    a.flush()
    b.daemon.tick()
    b.flush()

    (risk,) = b.daemon.risks  # not `.ensemble/config.json`: both clones created it, but identically
    assert (risk["path"], risk["member"], risk["confidence"], risk["severity"]) == (
        "src/billing.py",
        "alice",
        "certain",
        "high",
    )
    wait_for(lambda: b.daemon.inbox.count("high") == 1, what="bob's merge-risk note")
    wait_for(lambda: a.daemon.inbox.count("high") == 1, what="alice's merge-risk note")
    assert "merge risk: src/billing.py with alice" in b.daemon.status()["text"]

    # bob's agent tries to finish: it is asked to look first, once
    out = bob.hook("stop", {"stop_hook_active": False})
    assert out is not None
    assert out["decision"] == "block"
    assert "src/billing.py" in out["reason"]
    assert bob.hook("stop", {"stop_hook_active": True}) is None
    assert bob.hook("stop", {"stop_hook_active": False}) is None  # already shown

    capsys.readouterr()
    assert alice.cli("conflicts") == 1
    assert "bob" in capsys.readouterr().out


def test_stop_never_blocks_when_interrupts_are_off(team):
    alice, bob, _ = team
    bob.hook("session-start")
    creds_file = bob.home / "ensemble" / "credentials.json"
    creds = json.loads(creds_file.read_text())
    for entry in creds.values():
        entry["prefs"]["interrupt"] = False
    creds_file.write_text(json.dumps(creds))
    admin = alice.client()
    admin.send_message("bob", "urgent?")  # info severity: never blocks anyway
    assert bob.hook("stop") is None


def test_daemon_cli_lifecycle(team, capsys):
    _, bob, _ = team
    bob.activate()
    runtime = Runtime.for_root(str(bob.repo))
    try:
        assert bob.cli("daemon", "start") == 0
        assert "daemon running" in capsys.readouterr().out
        hello = control.running(runtime)
        assert hello is not None
        assert hello["pid"] != os.getpid()  # a real detached process
        wait_for(lambda: (control.ask(runtime, {"op": "status"}) or {}).get("inbox_live"), what="daemon inbox")
        assert bob.cli("daemon", "status") == 0
        assert "inbox:  live" in capsys.readouterr().out
        assert bob.cli("statusline") == 0
        assert capsys.readouterr().out.strip() == "ensemble: in sync"
        assert bob.cli("daemon", "start") == 0  # idempotent
        assert f"pid {hello['pid']}" in capsys.readouterr().out
    finally:
        assert bob.cli("daemon", "stop") == 0
    assert control.running(runtime) is None
    assert not os.path.exists(runtime.socket_path)
    assert bob.cli("statusline") == 0
    assert capsys.readouterr().out.strip().endswith("ensemble: no daemon")


def test_stop_returns_only_once_the_checkout_lock_is_free(team):
    """`ensemble daemon restart` = stop + start: the new daemon must be able to take the lock at once,
    even when the old one is still flushing its outbox on the way out."""
    _, bob, _ = team
    bob.activate()
    runtime = Runtime.for_root(str(bob.repo))
    old = Daemon(load_config(str(bob.repo)), runtime)
    thread = threading.Thread(target=old.run, daemon=True)
    thread.start()
    wait_for(lambda: control.running(runtime), what="the daemon's socket")
    old.outbox.put(lambda: time.sleep(1.0))  # still sending when asked to stop
    old.outbox.put(lambda: None)

    assert control.stop(runtime)

    new = Daemon(load_config(str(bob.repo)), runtime)
    try:
        new.acquire()  # raises AlreadyRunning if the old daemon still holds the lock
    finally:
        new.shutdown()
        thread.join(5)
