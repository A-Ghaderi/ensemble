"""Clocks differ between laptops. A team server uses only its own clock; git sync and the landing turn
carry times written by one machine and read by another, so they must not trust them blindly."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from ensemble.client import load_config
from ensemble.client.landing import LandingLock
from ensemble.daemon import gitsync

sys.path.insert(0, str(Path(__file__).parents[1] / "integration"))
import test_git_sync

machines, remote = test_git_sync.machines, test_git_sync.remote  # their fixtures, used here too

HOURS = 3600.0


def _alices_sessions(bob) -> list[str]:
    return [s["agent"] for s in bob.client().status()["sessions"] if s["member_name"] == "alice-test"]


class _Sync:
    """A machine's git sync with its clock *offset* seconds from the true time."""

    def __init__(self, machine, offset: float) -> None:
        self.machine = machine
        machine.use()
        self.syncer = gitsync.Syncer(
            load_config(str(machine.repo)), str(machine.repo), clock=lambda: time.time() + offset
        )
        self.cfg = self.syncer.cfg

    def round(self) -> gitsync.Report:
        self.machine.use()  # the machine's own server and keys
        return self.syncer.round()


def _syncer(machine, offset: float) -> _Sync:
    return _Sync(machine, offset)


def _up(alice, bob) -> None:
    for m in (alice, bob):
        assert m.run("up", "--git-sync", "--port", str(m.port), "--agents", "none") == 0


def test_a_teammate_whose_clock_runs_hours_behind_is_still_seen(machines):
    alice, bob = machines
    _up(alice, bob)
    alice.client().upsert_session(external_id="c", agent="codex", focus="checkout totals")
    bob_sync = _syncer(bob, 0)
    bob_sync.round()  # bob was fetching already
    _syncer(alice, -2 * HOURS).round()  # her snapshot says it was taken two hours ago
    bob_sync.round()
    assert _alices_sessions(bob) == ["codex"]
    state = gitsync.load_state(bob_sync.cfg.project_id)
    assert abs(state["mirrors"]["alice-test"]["offset"] - 2 * HOURS) < 60
    assert any("work from" in line and "2 h" not in line for line in gitsync.describe(state, time.time()))


def test_after_a_day_offline_the_measured_offset_still_tells_fresh_from_stale(machines):
    alice, bob = machines
    _up(alice, bob)
    a = alice.client()
    session = a.upsert_session(external_id="c", agent="codex", focus="checkout totals")
    bob_sync = _syncer(bob, 0)
    bob_sync.round()
    _syncer(alice, -2 * HOURS).round()
    bob_sync.round()  # offset measured: two hours

    # bob's laptop sleeps for a day; alice keeps working, her clock still two hours behind
    state_path = gitsync.state_path(bob_sync.cfg.project_id)
    state = gitsync.load_state(bob_sync.cfg.project_id)
    state["last_fetch"] = time.time() - 24 * HOURS
    gitsync._write_private(state_path, state)
    a.heartbeat(session["id"], focus="refunds now")
    _syncer(alice, -2 * HOURS).round()
    bob_sync.round()
    assert _alices_sessions(bob) == ["codex"], "fresh work, by her clock two hours old: not stale"

    # and a snapshot that really sat on the remote for hours still ends her sessions here
    state = gitsync.load_state(bob_sync.cfg.project_id)
    state["last_fetch"] = time.time() - 24 * HOURS
    gitsync._write_private(state_path, state)
    a.heartbeat(session["id"], focus="something else")
    _syncer(alice, -5 * HOURS).round()  # taken three hours before her usual clock: old work
    bob_sync.round()
    assert _alices_sessions(bob) == []


def test_a_landing_turn_taken_over_by_a_fast_clock_is_not_given_back_by_its_first_holder(machines):
    """A clock far enough ahead sees a live turn as expired and takes it (turns are minutes long, so
    this needs a clock wrong by many minutes). Pushes stay safe: git refuses a push that isn't on top,
    and `land` rebases and tries again. What must not happen is the first holder freeing the new turn."""
    alice, bob = machines
    alice.use()
    a_lock = LandingLock(gitsync.Transport(str(alice.repo)), "alice")
    assert a_lock.acquire(ttl=15 * 60) is None
    bob.use()
    b_lock = LandingLock(gitsync.Transport(str(bob.repo)), "bob", clock=lambda: time.time() + 1 * HOURS)
    assert b_lock.acquire(ttl=15 * 60) is None  # taken over
    alice.use()
    assert a_lock.renew(15 * 60) is False  # alice learns she lost it
    a_lock.release()
    bob.use()
    held = b_lock.holder()
    assert held is not None
    assert held.member == "bob"


def test_a_clock_set_back_is_not_mistaken_for_a_replay(machines):
    """An NTP correction moves a clock back: her next snapshot has an earlier time than the last one,
    and bob still takes it (replays are told by the snapshot's sequence number)."""
    alice, bob = machines
    _up(alice, bob)
    alice.client().upsert_session(external_id="c", agent="codex", focus="checkout totals")
    bob_sync = _syncer(bob, 0)
    _syncer(alice, 0).round()
    bob_sync.round()
    alice.client().upsert_session(external_id="d", agent="cursor", focus="refunds")
    _syncer(alice, -3 * HOURS).round()
    assert bob_sync.round().teammates["alice-test"] == "mirrored"
    assert sorted(_alices_sessions(bob)) == ["codex", "cursor"]
