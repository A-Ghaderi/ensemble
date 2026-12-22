"""A person approves their agents' changes to interfaces other files use, before ``land`` pushes them."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from ensemble.cli import app as cli
from ensemble.cli.commands import land as land_cmd
from ensemble.client import approvals
from ensemble.integrations.claude_code import hooks

CART = "def total(items):\n    return sum(items)\n\n\ndef _helper():\n    return 1\n\n\ndef unused(x):\n    return x\n"
CHECKOUT = "from cart import total\n\n\ndef pay(items):\n    return total(items)\n"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture(autouse=True)
def person(monkeypatch):
    """These tests play the person: no agent's shell markers (the suite itself may run inside one)."""
    for name in approvals.AGENT_MARKERS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(land_cmd, "POLL", 0.05)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", str(bare), str(work))
    _git(work, "config", "user.name", "alice")
    _git(work, "config", "user.email", "alice@team.invalid")
    (work / "cart.py").write_text(CART)
    (work / "checkout.py").write_text(CHECKOUT)
    _git(work, "add", ".")
    _git(work, "commit", "-qm", "init")
    _git(work, "push", "-q", "-u", "origin", "HEAD:main")
    monkeypatch.chdir(work)
    return work


def _edit(repo: Path, old: str, new: str, *, commit: bool = True) -> None:
    path = repo / "cart.py"
    path.write_text(path.read_text().replace(old, new))
    if commit:
        _git(repo, "commit", "-qam", f"change {old.split('(', maxsplit=1)[0]}")


def _require(repo: Path) -> None:
    assert cli.main(["approvals", "--require", "on"]) == 0
    _git(repo, "add", ".ensemble/team.json")
    _git(repo, "commit", "-qm", "require approval")
    _git(repo, "push", "-q", "origin", "HEAD:main")


def test_only_changes_to_definitions_other_files_use_need_approval(repo):
    _edit(repo, "def total(items):", "def total(items, tax):", commit=False)
    _edit(repo, "def _helper():", "def _helper(n):", commit=False)  # private
    _edit(repo, "def unused(x):", "def unused(x, y):", commit=False)  # nobody calls it
    base = _git(repo, "rev-parse", "HEAD").strip()
    found = approvals.changes(str(repo), base)
    assert [(c.symbol, c.kind, c.before, c.after, c.used_in) for c in found] == [
        ("total", "changed", "def total(items)", "def total(items, tax)", ["checkout.py"])
    ]
    assert not found[0].approved


def test_an_approval_covers_that_exact_change_only(repo):
    _edit(repo, "def total(items):", "def total(items, tax):", commit=False)
    base = _git(repo, "rev-parse", "HEAD").strip()
    approvals.approve(str(repo), approvals.changes(str(repo), base))
    assert [c.approved for c in approvals.changes(str(repo), base)] == [True]
    _edit(repo, "def total(items, tax):", "def total(items, tax, discount):", commit=False)
    assert [c.approved for c in approvals.changes(str(repo), base)] == [False]  # changed again: ask again


def test_land_waits_for_a_persons_approval_and_force_does_not_skip_it(repo, capsys):
    _require(repo)
    _edit(repo, "def total(items):", "def total(items, tax=0):")
    capsys.readouterr()
    assert cli.main(["land", "--no-test"]) == land_cmd.NEEDS_APPROVAL
    shown = capsys.readouterr().out
    assert "cart.py: def total(items) → def total(items, tax=0) (used in checkout.py)" in shown
    assert "agents can't approve" in shown
    assert cli.main(["land", "--no-test", "--force"]) == land_cmd.NEEDS_APPROVAL
    assert "tax=0" not in _git(repo, "show", "origin/main:cart.py")

    assert cli.main(["approve", "--yes"]) == 0
    assert cli.main(["land", "--no-test"]) == 0
    assert "tax=0" in _git(repo, "show", "origin/main:cart.py")


def test_without_the_team_setting_land_does_not_ask(repo):
    _edit(repo, "def total(items):", "def total(items, tax=0):")
    assert cli.main(["land", "--no-test"]) == 0


def test_a_branch_cannot_turn_approval_off_for_its_own_landing(repo, capsys):
    _require(repo)
    assert cli.main(["approvals", "--require", "off"]) == 0
    _git(repo, "commit", "-qam", "no approval")
    capsys.readouterr()
    assert cli.main(["land", "--no-test"]) == land_cmd.NEEDS_APPROVAL
    assert "approve_interfaces: true → approve_interfaces: false" in capsys.readouterr().out


def test_agents_cannot_approve_or_change_the_setting(repo, monkeypatch, capsys):
    _require(repo)
    _edit(repo, "def total(items):", "def total(items, tax=0):")
    monkeypatch.setenv("CLAUDECODE", "1")
    assert cli.main(["approve", "--yes"]) == 3
    assert "Agents can't approve" in capsys.readouterr().out
    assert cli.main(["approvals", "--require", "off"]) == 3
    assert approvals.load(str(repo)) == {}
    assert json.loads((repo / ".ensemble" / "team.json").read_text())["land"]["approve_interfaces"] is True


def test_approving_from_a_terminal_asks_first(repo, monkeypatch, capsys):
    _edit(repo, "def total(items):", "def total(items, tax=0):")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    assert cli.main(["approve", "--base", "HEAD~1"]) == 1
    assert approvals.load(str(repo)) == {}
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    assert cli.main(["approve", "--base", "HEAD~1"]) == 0
    assert len(approvals.load(str(repo))) == 1


def test_approve_needs_a_terminal_or_yes(repo, monkeypatch, capsys):
    _edit(repo, "def total(items):", "def total(items, tax=0):")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["approve", "--base", "HEAD~1"]) == 2
    assert "confirm" in capsys.readouterr().err


def test_the_agent_is_told_at_the_edit_when_the_team_wants_approval(repo):
    _require(repo)
    note = approvals.agent_note(
        str(repo), "cart.py", [{"symbol": "total", "kind": "changed", "before": "a", "after": "b"}]
    )
    assert note is not None
    assert "you can't approve it yourself" in note
    assert approvals.agent_note(str(repo), "cart.py", [{"symbol": "unused", "kind": "changed"}]) is None
    assert hooks._joined("updates", note).startswith("updates\n\n[Ensemble] You changed the interface of `total`")
    assert hooks._joined(None, None) == ""


def test_approvals_json_lists_changes_for_the_panel(repo, capsys):
    _edit(repo, "def total(items):", "def total(items, tax=0):", commit=False)
    capsys.readouterr()
    assert cli.main(["approvals", "--json", "--base", "HEAD"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["required"] is False
    assert [c["symbol"] for c in shown["changes"]] == ["total"]
