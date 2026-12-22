"""Long days: a session that piles up thousands of edits, notifications nobody reads, a debug log left
on, many worktrees of one repository. Nothing slows down and nothing grows without bound."""

from __future__ import annotations

import os
import statistics
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from ensemble.daemon.inbox import MAX_NOTES, Inbox
from ensemble.integrations.claude_code import entry
from ensemble.server.app import create_app
from support.live_team import ENV_VARS, HAS_GIT, make_team, running_server

EDITS = 3000


@pytest.fixture
def api(tmp_path):
    client = TestClient(create_app(db_path=str(tmp_path / "e.db"), admin_token="adm"))
    made = client.post(
        "/api/v1/admin/projects", json={"name": "shop", "admin_name": "alice"}, headers={"Authorization": "Bearer adm"}
    )
    project = made.json()
    joined = client.post(
        "/api/v1/join", json={"project_id": project["project"]["id"], "join_code": project["join_code"], "name": "bob"}
    )
    base = f"/api/v1/p/{project['project']['id']}"
    alice = {"Authorization": f"Bearer {project['admin_token']}"}
    bob = {"Authorization": f"Bearer {joined.json()['token']}"}
    return client, base, alice, bob


def test_a_long_session_does_not_slow_the_calls_hooks_make(api):
    client, base, alice, bob = api
    mine = client.post(f"{base}/sessions", json={"agent": "claude-code", "external_id": "a"}, headers=alice).json()[
        "id"
    ]
    theirs = client.post(f"{base}/sessions", json={"agent": "claude-code", "external_id": "b"}, headers=bob).json()[
        "id"
    ]

    def hook_calls() -> float:
        took = []
        for i in range(15):
            start = time.perf_counter()
            path = f"src/f{i % 50}.py"
            client.post(f"{base}/check", json={"session_id": mine, "path": path}, headers=alice)
            client.post(f"{base}/edits", json={"session_id": mine, "path": path, "symbols": ["fn"]}, headers=alice)
            client.get(
                f"{base}/notifications",
                params={"session_id": mine, "limit": 20, "mark_delivered": "true"},
                headers=alice,
            )
            took.append(time.perf_counter() - start)
        return statistics.median(took)

    fresh = hook_calls()
    for i in range(EDITS):  # a teammate's long day on the same files: thousands of edits and warnings
        client.post(
            f"{base}/edits", json={"session_id": theirs, "path": f"src/f{i % 50}.py", "symbols": ["fn"]}, headers=bob
        )
    later = hook_calls()
    assert later < 3 * fresh + 0.005, f"{fresh * 1000:.1f} ms fresh, {later * 1000:.1f} ms after {EDITS} edits"


def test_notes_nobody_asks_for_dont_pile_up_in_the_daemon():
    inbox = Inbox()
    inbox.ready()
    for note_id in range(1, 3 * MAX_NOTES):
        inbox.add({"id": note_id, "session_id": "an-ended-session", "severity": "low", "title": "x"})
    assert len(inbox._notes) == MAX_NOTES
    assert min(inbox._notes) == 2 * MAX_NOTES  # the newest are kept


def test_a_debug_log_left_on_stays_small(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("ENSEMBLE_DEBUG", "1")
    monkeypatch.setattr(entry, "MAX_DEBUG_LOG", 10_000)
    for i in range(2000):
        entry.debug(f"line {i} " + "x" * 50)
    logs = list((tmp_path / "ensemble").glob("hook.log*"))
    assert sum(p.stat().st_size for p in logs) < 2 * 10_000 + 200
    assert len(logs) == 2


@pytest.mark.skipif(not HAS_GIT, reason="git not installed")
def test_many_worktrees_are_separate_agents_that_see_each_other(tmp_path, monkeypatch, capsys):
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    with running_server(tmp_path / "db.sqlite") as url:
        alice, _, _ = make_team(url, tmp_path, monkeypatch, capsys)
        subprocess.run(["git", "add", "-A"], cwd=alice.repo, env=env, check=True)
        subprocess.run(["git", "commit", "-qm", "ensemble"], cwd=alice.repo, env=env, check=True)
        trees = []
        for i in range(12):
            tree = tmp_path / f"agent-{i}"
            subprocess.run(
                ["git", "worktree", "add", "-q", "-b", f"agent-{i}", str(tree)], cwd=alice.repo, env=env, check=True
            )
            trees.append(tree)
        for i, tree in enumerate(trees):
            alice.repo = tree  # the same person, another checkout and another agent
            alice.hook("session-start", {"source": "startup"}, claude_session=f"claude-{i}")
        sessions = [s for s in alice.client().status()["sessions"] if s["member_name"] == "alice"]
        assert len(sessions) == 12
        # two of them edit the same function: the second is told about the first
        first, second = trees[3], trees[7]
        alice.repo = first
        old, new = "rate = 0.2", "rate = 0.25"
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": str(first / "src/billing.py"), "old_string": old, "new_string": new},
        }
        alice.hook("pre-tool-use", {**payload, "tool_use_id": "t"}, claude_session="claude-3")
        (first / "src/billing.py").write_text((first / "src/billing.py").read_text().replace(old, new))
        alice.hook("post-tool-use", {**payload, "tool_response": {"success": True}}, claude_session="claude-3")
        alice.repo = second
        payload["tool_input"]["file_path"] = str(second / "src/billing.py")
        warned = alice.hook("pre-tool-use", {**payload, "tool_use_id": "t"}, claude_session="claude-7")
        assert "billing.py" in str(warned), warned
