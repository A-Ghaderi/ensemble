"""One project across several repositories: each repository's paths are its own (``backend/…``)."""

from __future__ import annotations

import json

import pytest

from ensemble.client import Client
from support.live_team import ENV_VARS, Member, make_repo, make_team, running_server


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


def config(member: Member) -> dict:
    return json.loads((member.repo / ".ensemble" / "config.json").read_text())


def test_same_paths_in_two_repositories_do_not_collide(team, capsys):
    alice, bob, _ = team
    assert alice.cli("repo", "backend") == 0
    assert "backend/…" in capsys.readouterr().out
    assert bob.cli("repo", "frontend") == 0
    assert config(bob)["repo"] == "frontend"

    alice_edit, _ = alice.edit("src/billing.py", "rate = 0.2", "rate = 0.21")
    assert alice_edit is None  # nothing in the way
    assert alice.cli("claim", "src/billing.py", "--exclusive") == 0
    claims = alice.client().list_claims()
    assert {c["pattern"] for c in claims} >= {"backend/src/billing.py"}

    pre, _ = bob.edit("src/billing.py", "rate = 0.2", "rate = 0.3")  # the frontend's own billing.py
    assert pre is None
    capsys.readouterr()
    assert bob.cli("check", "src/billing.py", "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["results"]["src/billing.py"]["decision"] == "allow"  # keyed as asked

    assert bob.cli("repo", "backend") == 0  # now bob's clone is (another clone of) the backend
    capsys.readouterr()
    assert bob.cli("check", "src/billing.py", "--json") == 1
    assert json.loads(capsys.readouterr().out)["denied"] == ["src/billing.py"]


def test_a_second_repository_joins_the_project_from_another_checkout(team, tmp_path, capsys):
    alice, _, pid = team
    assert alice.cli("repo", "backend") == 0
    web = Member("alice", make_repo(tmp_path / "alice-web"), alice.home, alice.mp)
    assert web.cli("repo", "backend", "--from", str(alice.repo)) == 2
    assert "already called 'backend'" in capsys.readouterr().err
    assert web.cli("repo", "web", "--from", str(alice.repo)) == 0
    assert "ensemble install" in capsys.readouterr().out
    assert config(web)["project_id"] == pid
    assert config(web)["repo"] == "web"
    web.activate()
    status = web.client().status()  # the same member's token works here: no second join
    assert status["project"]["id"] == pid
    assert web.cli("repo", "../x") == 2
    assert web.cli("repo", "") == 0
    assert "repo" not in config(web)


def test_the_client_sends_project_paths_and_returns_repository_paths(monkeypatch):
    sent: list = []
    client = Client("http://ensemble.test", "p", "t", repo="api")

    def fake(method, path, body=None, params=None, **kw):
        sent.append((path, body, params))
        if path.endswith("/check/batch"):
            return {"results": {p: {"decision": "allow"} for p in body["paths"]}}
        return {}

    monkeypatch.setattr(client, "request", fake)
    client.declare_intent(title="x", scope=["src/a.py", "api/src/b.py"])
    client.claim(patterns=["src/**"], mode="exclusive")
    client.record_edit(path="src/a.py", imports=["src/b.py"], symbols=["f"])
    client.report_workspace("k", {"files": {"src/a.py": {}}})
    client.file_history("src/a.py")
    assert client.check_batch(["src/a.py"])["results"] == {"src/a.py": {"decision": "allow"}}
    assert sent[0][1]["scope"] == ["api/src/a.py", "api/src/b.py"]  # never prefixed twice
    assert sent[1][1]["patterns"] == ["api/src/**"]
    assert (sent[2][1]["path"], sent[2][1]["imports"], sent[2][1]["symbols"]) == (
        "api/src/a.py",
        ["api/src/b.py"],
        ["f"],
    )
    assert list(sent[3][1]["files"]) == ["api/src/a.py"]
    assert sent[4][2] == {"path": "api/src/a.py"}
    assert sent[5][1]["paths"] == ["api/src/a.py"]
