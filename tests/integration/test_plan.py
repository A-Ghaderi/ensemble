"""``ensemble plan``: plan, save, then send: a decision, a message per teammate, and my own intent."""

from __future__ import annotations

import json

import pytest

from ensemble import planning
from support.live_team import ENV_VARS, make_team, running_server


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


def fake_model(monkeypatch, asked: list) -> None:
    def ask(system: str, user: str, schema: dict) -> dict:
        asked.append(json.loads(user))
        return {
            "parts": [
                {"title": "Add tax rounding", "description": "round_tax(x) -> float", "files": ["src/billing.py"],
                 "depends_on": [], "member": "alice"},
                {"title": "Use rounding in core", "description": "call round_tax", "files": ["src/core.py"],
                 "depends_on": [1], "member": "bob"},
            ],
            "notes": "Part 1 first.",
        }  # fmt: skip

    monkeypatch.setattr(planning, "choose_asker", lambda via="auto": ask)


def test_plan_then_send(team, monkeypatch, capsys):
    alice, bob, _ = team
    asked: list = []
    fake_model(monkeypatch, asked)
    assert alice.cli("plan", "Round", "taxes", "everywhere", "--to", "alice,bob") == 0
    out = capsys.readouterr().out
    assert "1. Add tax rounding  [alice]" in out
    assert "ensemble plan --send" in out
    assert asked[0]["task"] == "Round taxes everywhere"
    assert asked[0]["members"] == ["alice", "bob"]
    assert "src/billing.py" in asked[0]["repository_files"]
    saved = alice.repo / ".git" / "ensemble-plan.json"
    assert json.loads(saved.read_text())["parts"][1]["member"] == "bob"

    assert alice.cli("plan", "--send") == 0
    out = capsys.readouterr().out
    assert "part 1: declared as your intent" in out
    assert "part 2: sent to bob" in out
    alice.activate()
    status = alice.client().status()
    assert [(i["member_name"], i["title"], i["scope"]) for i in status["intents"]] == [
        ("alice", "Add tax rounding", ["src/billing.py"])
    ]
    assert any(d["title"] == "Plan: Round taxes everywhere" for d in status["decisions"])
    bob.activate()
    inbox = bob.client().notifications()
    texts = [n["body"] for n in inbox["notifications"]] if isinstance(inbox, dict) else [n["body"] for n in inbox]
    assert any("Yours is part 2: Use rounding in core" in t and "Wait for: part 1 (alice" in t for t in texts)


def test_plan_refuses_unknown_members_and_missing_models(team, monkeypatch, capsys):
    alice, _, _ = team
    fake_model(monkeypatch, [])
    assert alice.cli("plan", "x", "--to", "alice,zed") == 2
    assert "not members of this project: zed" in capsys.readouterr().err
    monkeypatch.setattr(planning, "choose_asker", lambda via="auto": None)
    assert alice.cli("plan", "x") == 2
    assert "planning needs Claude" in capsys.readouterr().err
    assert alice.cli("plan") == 2
