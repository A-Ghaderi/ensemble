"""``ensemble report`` against a real server: the hooks fill this checkout's ledger, the report reads it."""

from __future__ import annotations

import json

import pytest

from ensemble.client import ledger
from support.live_team import ENV_VARS, make_team, running_server

SECRET_PROMPT = "Rename the invoice helpers, the code word is PELICAN-7"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    with running_server(tmp_path_factory.mktemp("db") / "ensemble.db") as url:
        yield url


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def team(server, tmp_path, monkeypatch, capsys):
    return make_team(server, tmp_path, monkeypatch, capsys)


def test_the_report_counts_what_bobs_agent_was_shown_and_did(team, capsys):
    alice, bob, _ = team
    alice.hook("session-start", {"source": "startup"})
    alice.edit("src/billing.py", "rate = 0.2", "rate = Decimal('0.2')")

    bob.hook("session-start", {"source": "startup"})
    bob.hook("user-prompt-submit", {"prompt": SECRET_PROMPT})
    pre, _ = bob.edit("src/billing.py", "return amount * rate", "return round(amount * rate, 2)")
    assert "alice" in pre["hookSpecificOutput"]["additionalContext"]  # warned, and made the edit anyway
    # warned again, and this time the agent left it
    tool_input = {"file_path": str(bob.repo / "src" / "billing.py"), "old_string": "rate", "new_string": "r"}
    again = bob.hook("pre-tool-use", {"tool_name": "Edit", "tool_input": tool_input, "tool_use_id": "t2"})
    assert again is not None
    assert alice.cli("claim", "src/core.py", "--exclusive", "--reason", "rewriting the runner") == 0
    pre, _ = bob.edit("src/core.py", "return 1", "return 2")
    assert pre["hookSpecificOutput"]["permissionDecision"] == "deny"
    capsys.readouterr()

    assert bob.cli("report", "--json") == 0
    r = json.loads(capsys.readouterr().out)
    assert r["member"] == "bob"
    checks = r["checks"]
    assert (checks["warned"], checks["warned_not_made"], checks["blocked"]) == (2, 1, 1)
    assert checks["edits"] == 1
    assert r["context"]["tokens"] > 0
    sources = {s["source"] for s in r["context"]["by_source"]}
    assert {"session briefings", "checks before edits"} <= sources
    files = {p["path"]: p for p in r["conflicts"]["files"]}
    assert set(files) == {"src/billing.py", "src/core.py"}
    assert "alice" in files["src/billing.py"]["with"]
    assert {p["outcome"] for p in files.values()} == {"not landed yet"}
    assert r["landings"]["attempts"] == 0
    team_part = r["team"]
    assert team_part["warnings"]["warnings"] >= 1
    assert {m["name"] for m in team_part["members"]} == {"alice", "bob"}

    # the ledger keeps sizes and paths, never what the agent was told or asked
    text = (bob.repo / ".git" / ledger.FILE).read_text()
    assert "PELICAN" not in text
    assert "rewriting the runner" not in text
    assert "alice" not in text

    assert bob.cli("report") == 0
    shown = capsys.readouterr().out
    for heading in ("Conflicts", "Warnings before an edit", "Landings", "What it cost", "The team"):
        assert heading in shown
    assert "did not make that edit 1 of 2 times" in shown

    assert bob.cli("uninstall") == 0
    assert "local record" in capsys.readouterr().out
    assert not (bob.repo / ".git" / ledger.FILE).exists()


def test_the_report_still_shows_this_checkout_when_the_server_is_down(team, capsys, monkeypatch):
    alice, _, _ = team
    alice.hook("session-start", {"source": "startup"})
    capsys.readouterr()
    from ensemble.client.api import Client
    from ensemble.client.errors import Unreachable

    def down(*_a, **_k):
        raise Unreachable("connection refused")

    monkeypatch.setattr(Client, "digest", down)
    assert alice.cli("report") == 0
    shown = capsys.readouterr().out
    assert "didn't answer" in shown
    assert "session briefings" in shown
