"""``ensemble land``: one teammate at a time rebases, tests and pushes, through a lock ref on the remote."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ensemble.cli import app as cli
from ensemble.cli.commands import land as land_cmd
from ensemble.client.landing import LOCK_REF, LandingLock, land_settings
from ensemble.daemon.gitsync import Transport

MOD = "def total(items):\n    return sum(items)\n\n\ndef tax(x):\n    return x * 0.2\n"
PY = shlex.quote(sys.executable)
OK, FAILS = f"{PY} -c pass", f"{PY} -c 'import sys; sys.exit(1)'"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    seed = tmp_path / "seed"
    _git(tmp_path, "clone", "-q", str(bare), str(seed))
    (seed / "mod.py").write_text(MOD)
    _git(seed, "add", ".")
    _git(seed, "-c", "user.name=seed", "-c", "user.email=s@x", "commit", "-qm", "init")
    _git(seed, "push", "-q", "origin", "HEAD:main")
    return bare


@pytest.fixture
def clone(tmp_path: Path, remote: Path, monkeypatch):
    monkeypatch.setattr(land_cmd, "POLL", 0.05)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

    def make(name: str) -> Path:
        repo = tmp_path / name
        _git(tmp_path, "clone", "-q", str(remote), str(repo))
        _git(repo, "config", "user.name", name)
        _git(repo, "config", "user.email", f"{name}@team.invalid")
        return repo

    return make


def _as(repo: Path, monkeypatch, machine: str | None = None) -> None:
    monkeypatch.chdir(repo)
    monkeypatch.setenv("XDG_DATA_HOME", str(repo.parent / f"{machine or repo.name}-data"))


def _commit(repo: Path, old: str, new: str, message: str) -> None:
    path = repo / "mod.py"
    path.write_text(path.read_text().replace(old, new))
    _git(repo, "commit", "-qam", message)


def _remote_log(remote: Path) -> list[str]:
    return _git(remote, "log", "--format=%an: %s", "main").splitlines()


# --------------------------------------------------------------------------- the lock


def test_one_turn_at_a_time_with_takeover_of_expired_turns(clone, monkeypatch):
    alice_repo, bob_repo = clone("alice"), clone("bob")
    _as(alice_repo, monkeypatch)
    alice = LandingLock(Transport(str(alice_repo)), "alice")
    assert alice.acquire(60) is None
    _as(bob_repo, monkeypatch)
    bob = LandingLock(Transport(str(bob_repo)), "bob")
    held = bob.acquire(60)
    assert held is not None
    assert held.member == "alice"
    assert held.expires - held.at == 60
    bob.release()  # not his: does nothing
    assert LandingLock(Transport(str(bob_repo)), "bob").holder().member == "alice"

    assert alice.renew(-1)  # alice's turn runs out (her landing crashed)
    assert bob.acquire(60) is None  # so bob takes it over
    assert not alice.renew(60)  # and alice can't take it back by renewing
    alice.release()  # nor delete bob's
    assert bob.holder().member == "bob"
    bob.release()
    assert bob.holder() is None


def test_a_turn_left_by_this_machine_and_member_is_taken_back(clone, monkeypatch):
    repo = clone("alice")
    _as(repo, monkeypatch)
    assert LandingLock(Transport(str(repo)), "alice").acquire(600) is None  # then the process died
    assert LandingLock(Transport(str(repo)), "alice").acquire(600) is None


# --------------------------------------------------------------------------- landing


def test_land_rebases_tests_pushes_and_frees_the_turn(clone, remote, monkeypatch, capsys):
    alice, bob = clone("alice"), clone("bob")
    _commit(alice, "return sum(items)", "return sum(items, 0)", "alice: totals start at 0")
    _commit(bob, "return x * 0.2", "return round(x * 0.2, 2)", "bob: round tax")
    _as(alice, monkeypatch)
    assert cli.main(["land", "--test", OK]) == 0
    _as(bob, monkeypatch)
    assert cli.main(["land", "--test", OK]) == 0  # behind alice: rebased, not rejected
    shown = capsys.readouterr().out
    assert "Running the tests" in shown
    assert "Landed 1 commit on origin/main" in shown
    assert _remote_log(remote)[:2] == ["bob: bob: round tax", "alice: alice: totals start at 0"]
    assert LOCK_REF not in _git(remote, "for-each-ref", "--format=%(refname)")
    assert cli.main(["land"]) == 0
    assert "Nothing to land" in capsys.readouterr().out


def test_land_refuses_uncommitted_work_and_a_rebase_under_way(clone, monkeypatch, capsys):
    repo = clone("alice")
    _as(repo, monkeypatch)
    (repo / "mod.py").write_text(MOD + "\n# wip\n")
    assert cli.main(["land"]) == 2
    assert "uncommitted changes" in capsys.readouterr().err


def test_a_conflict_stops_with_the_files_and_frees_the_turn(clone, remote, monkeypatch, capsys):
    alice, bob = clone("alice"), clone("bob")
    _commit(alice, "return x * 0.2", "return x * 0.25", "alice: new rate")
    _commit(bob, "return x * 0.2", "return x * 0.3", "bob: other rate")
    _as(alice, monkeypatch)
    assert cli.main(["land", "--no-test"]) == 0
    _as(bob, monkeypatch)
    assert cli.main(["land", "--no-test"]) == land_cmd.CONFLICT
    shown = capsys.readouterr().out
    assert "conflicts in:" in shown
    assert "mod.py" in shown
    assert LOCK_REF not in _git(remote, "for-each-ref", "--format=%(refname)")
    assert cli.main(["land"]) == 2
    assert "a rebase is under way" in capsys.readouterr().err


def test_each_landing_and_how_it_ended_goes_in_the_local_ledger(clone, monkeypatch):
    from ensemble.client import ledger

    alice, bob = clone("alice"), clone("bob")
    _commit(alice, "return x * 0.2", "return x * 0.25", "alice: new rate")
    _commit(bob, "return x * 0.2", "return x * 0.3", "bob: other rate")
    _as(alice, monkeypatch)
    assert cli.main(["land", "--no-test"]) == 0
    _as(bob, monkeypatch)
    assert cli.main(["land", "--no-test"]) == land_cmd.CONFLICT
    assert cli.main(["land"]) == 2  # a rebase under way: no landing attempted, nothing recorded
    (landed,) = ledger.read(str(alice))
    assert (landed["kind"], landed["code"], landed["files"]) == ("land", 0, ["mod.py"])
    (stopped,) = ledger.read(str(bob))
    assert (stopped["code"], stopped["conflicted"]) == (land_cmd.CONFLICT, ["mod.py"])


def test_failing_tests_push_nothing(clone, remote, monkeypatch, capsys):
    alice = clone("alice")
    _commit(alice, "return x * 0.2", "return x * 0.25", "alice: new rate")
    _as(alice, monkeypatch)
    before = _remote_log(remote)
    assert cli.main(["land", "--test", FAILS]) == land_cmd.TESTS_FAILED
    assert "nothing was pushed" in capsys.readouterr().out
    assert _remote_log(remote) == before


def test_land_waits_for_the_turn_and_takes_an_expired_one(clone, remote, monkeypatch, capsys):
    alice, carol = clone("alice"), clone("carol")
    _commit(alice, "return x * 0.2", "return x * 0.25", "alice: new rate")
    _as(carol, monkeypatch)
    holder = LandingLock(Transport(str(carol)), "carol")
    assert holder.acquire(600) is None
    _as(alice, monkeypatch)
    assert cli.main(["land", "--no-test", "--wait", "0.2"]) == land_cmd.NO_TURN
    shown = capsys.readouterr().out
    assert "Waiting for carol to finish landing" in shown
    _as(carol, monkeypatch)
    assert holder.renew(-1)  # carol's landing crashed: her turn runs out
    _as(alice, monkeypatch)
    assert cli.main(["land", "--no-test", "--wait", "0.2"]) == 0
    assert _remote_log(remote)[0] == "alice: alice: new rate"


def test_a_push_beaten_by_someone_without_land_rebases_and_tries_again(clone, remote, monkeypatch, capsys):
    alice, dave = clone("alice"), clone("dave")
    _commit(alice, "return x * 0.2", "return x * 0.25", "alice: new rate")
    _commit(dave, "return sum(items)", "return sum(items, 0)", "dave: pushes without land")
    once = alice.parent / "dave-pushed"
    # the first test run is when dave pushes past the turn; the second run sees nothing new
    sneaky = f"test -e {once} || (git -C {dave} push -q origin HEAD:main && touch {once})"
    _as(alice, monkeypatch)
    assert cli.main(["land", "--test", sneaky]) == 0
    assert "moved while you landed" in capsys.readouterr().out
    assert _remote_log(remote)[:2] == ["alice: alice: new rate", "dave: dave: pushes without land"]


def test_a_branch_lands_as_a_rebased_branch_for_its_pull_request(clone, remote, monkeypatch, capsys):
    alice, bob = clone("alice"), clone("bob")
    _commit(bob, "return sum(items)", "return sum(items, 0)", "bob: on main")
    _as(bob, monkeypatch)
    assert cli.main(["land", "--no-test"]) == 0
    _git(alice, "checkout", "-qb", "alice/rate")
    _commit(alice, "return x * 0.2", "return x * 0.25", "alice: new rate")
    _as(alice, monkeypatch)
    assert cli.main(["land", "--no-test", "--onto", "main"]) == 0
    assert "open or update its pull request" in capsys.readouterr().out
    assert _git(remote, "log", "-1", "--format=%s", "alice/rate~1").strip() == "bob: on main"
    assert _remote_log(remote)[0] == "bob: bob: on main"  # main itself unchanged


def test_the_team_test_command_is_saved_in_team_json(clone, monkeypatch):
    repo = clone("alice")
    _as(repo, monkeypatch)
    assert cli.main(["land", "--test", OK, "--save"]) == 0
    assert land_settings(str(repo)) == {"test": OK}
    assert json.loads((repo / ".ensemble" / "team.json").read_text()) == {"land": {"test": OK}}


def _removing_tax(monkeypatch) -> None:
    """bob's Ensemble told him alice is removing `tax`."""
    removed = {"symbol": "tax", "kind": "removed", "before": "def tax(x)", "after": None}
    note = {"created_at": 9e12, "ref": {"by": "alice", "interface": [removed]}}  # "now", whatever the clock
    monkeypatch.setattr(land_cmd.time, "time", lambda: 9e12)
    cfg = SimpleNamespace(complete=True, member="bob")
    monkeypatch.setattr(land_cmd, "load_config", lambda root: cfg)
    fake = SimpleNamespace(notifications=lambda **kw: [note])
    monkeypatch.setattr("ensemble.client.Client.from_config", lambda *a, **k: fake)


def _report_uses_tax(bob: Path) -> None:
    (bob / "report.py").write_text("from mod import tax\n\n\ndef show(x):\n    return tax(x)\n")
    _git(bob, "add", "report.py")
    _git(bob, "commit", "-qm", "bob: report uses tax")


def test_land_warns_of_calls_to_a_function_a_teammate_is_removing_while_it_is_still_there(
    clone, remote, monkeypatch, capsys
):
    bob = clone("bob")
    _report_uses_tax(bob)
    _removing_tax(monkeypatch)
    _as(bob, monkeypatch)
    assert cli.main(["land", "--no-test"]) == 0  # `tax` is still on the remote: the call works there
    shown = capsys.readouterr().out
    assert "`tax` in report.py: alice is removing it" in shown
    assert "Tell alice about your calls" in shown
    assert _remote_log(remote)[0] == "bob: bob: report uses tax"


def test_land_refuses_new_calls_to_a_function_a_teammate_removed(clone, remote, monkeypatch, capsys):
    alice, bob = clone("alice"), clone("bob")
    _commit(alice, "\n\ndef tax(x):\n    return x * 0.2\n", "\n", "alice: tax goes")
    _git(alice, "push", "-q", "origin", "HEAD:main")
    _report_uses_tax(bob)
    _removing_tax(monkeypatch)
    _as(bob, monkeypatch)
    assert cli.main(["land", "--no-test"]) == land_cmd.REMOVED_IN_USE
    shown = capsys.readouterr().out
    assert "`tax` in report.py: alice removed it" in shown
    assert "Ask alice what replaces it" in shown
    assert cli.main(["land", "--no-test", "--force"]) == 0


def test_landing_marks_done_the_intents_it_covers(clone, monkeypatch, capsys):
    bob = clone("bob")
    _commit(bob, "return x * 0.2", "return round(x * 0.2, 2)", "bob: round tax")
    intents = [
        {"id": "int_1", "member_name": "bob", "status": "active", "title": "Round tax", "scope": ["mod.py"]},
        {"id": "int_2", "member_name": "bob", "status": "active", "title": "Docs", "scope": ["docs/**"]},
        {"id": "int_3", "member_name": "bob", "status": "active", "title": "Whatever I touch", "scope": []},
        {"id": "int_4", "member_name": "alice", "status": "active", "title": "Hers", "scope": []},
        {"id": "int_5", "member_name": "bob", "status": "done", "title": "Old", "scope": []},
    ]
    updated: dict[str, dict] = {}
    fake = SimpleNamespace(
        notifications=lambda **kw: [],
        list_intents=lambda **kw: intents,
        update_intent=lambda iid, **body: updated.setdefault(iid, body),
    )
    monkeypatch.setattr(land_cmd, "load_config", lambda root: SimpleNamespace(complete=True, member="bob"))
    monkeypatch.setattr("ensemble.client.Client.from_config", lambda *a, **k: fake)
    _as(bob, monkeypatch)
    assert cli.main(["land", "--no-test"]) == 0
    assert sorted(updated) == ["int_1", "int_3"]  # covers mod.py, or names no files; bob's, still open
    assert updated["int_1"]["status"] == "done"
    assert updated["int_1"]["handoff_note"].endswith(": bob: round tax")
    shown = capsys.readouterr().out
    assert "Marked done: Round tax" in shown
    assert "Docs" not in shown


def test_land_stops_once_when_teammates_landed_code_that_imports_your_change(clone, remote, monkeypatch, capsys):
    alice, bob, carol = clone("alice"), clone("bob"), clone("carol")
    _commit(alice, "return x * 0.2", "return x * 20", "alice: tax in percent")
    (bob / "report.py").write_text("from mod import tax\n\n\ndef line(x):\n    return tax(x)\n")
    _git(bob, "add", "report.py")
    _git(bob, "commit", "-qm", "bob: report")
    _as(bob, monkeypatch)
    assert cli.main(["land", "--test", OK]) == 0
    _as(alice, monkeypatch)
    assert cli.main(["land", "--test", OK]) == land_cmd.USES_YOUR_CHANGE
    shown = capsys.readouterr().out
    assert "report.py (bob) imports mod.py" in shown
    assert _remote_log(remote)[0] == "bob: bob: report"  # nothing pushed
    assert LOCK_REF not in _git(remote, "for-each-ref", "--format=%(refname)")
    assert cli.main(["land", "--test", OK]) == 0  # shown once: now it lands
    assert _remote_log(remote)[0] == "alice: alice: tax in percent"
    # a teammate's file that doesn't import what you changed doesn't stop you
    (carol / "notes.py").write_text("X = 1\n")
    _git(carol, "add", "notes.py")
    _git(carol, "commit", "-qm", "carol: notes")
    _commit(alice, "return sum(items)", "return sum(items, 0)", "alice: totals start at 0")
    _as(carol, monkeypatch)
    assert cli.main(["land", "--no-test"]) == 0
    _as(alice, monkeypatch)
    assert cli.main(["land", "--no-test"]) == 0
