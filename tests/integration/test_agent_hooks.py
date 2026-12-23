"""Codex, Gemini and Cursor hooks, and ``ensemble run``, against a real server."""

from __future__ import annotations

import io
import json
import sys
from typing import Any

import pytest

from ensemble.client import Client, load_config
from ensemble.integrations.agents import wrap
from ensemble.integrations.agents.entry import main as agent_hook
from support.live_team import ENV_VARS, Member, make_team, running_server


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    with running_server(tmp_path_factory.mktemp("db") / "ensemble.db") as url:
        yield url


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in (*ENV_VARS, "GEMINI_PROJECT_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ENSEMBLE_DAEMON", "off")


@pytest.fixture
def team(server, tmp_path, monkeypatch, capsys):
    return make_team(server, tmp_path, monkeypatch, capsys)


def hook(member: Member, agent: str, event: str, payload: dict[str, Any]) -> Any:
    member.activate()
    stdout = io.StringIO()
    assert agent_hook(agent, event, io.StringIO(json.dumps(payload)), stdout) == 0
    text = stdout.getvalue().strip()
    return json.loads(text) if text else None


def sessions_by_agent(member: Member) -> dict[str, dict[str, Any]]:
    return {s["agent"]: s for s in member.client().status()["sessions"]}


def test_codex_session_prompt_and_patch(team):
    alice, bob, _ = team
    base = {"session_id": "codex-1", "cwd": str(alice.repo)}
    out = hook(alice, "codex", "SessionStart", {**base, "source": "startup"})
    assert "Ensemble team briefing" in out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    hook(alice, "codex", "UserPromptSubmit", {**base, "prompt": "Use Decimal for the tax rate in billing"})
    patch = (
        "*** Begin Patch\n*** Update File: src/billing.py\n@@\n def compute_tax(amount):\n"
        "-    rate = 0.2\n+    rate = Decimal('0.2')\n*** End Patch\n"
    )
    call = {**base, "tool_name": "apply_patch", "tool_input": {"command": patch}}
    assert hook(alice, "codex", "PreToolUse", call) is None
    path = alice.repo / "src" / "billing.py"
    path.write_text(path.read_text().replace("rate = 0.2", "rate = Decimal('0.2')"))
    hook(alice, "codex", "PostToolUse", {**call, "tool_response": "Success. Updated: src/billing.py"})
    session = sessions_by_agent(alice)["codex"]
    assert session["focus"] == "Use Decimal for the tax rate in billing"
    edit = alice.client().file_history("src/billing.py")["recent_edits"][0]
    assert (edit["member_name"], edit["symbols"]) == ("alice", ["compute_tax"])

    # bob's Claude Code edit of the same function hears about alice's Codex work
    pre, _ = bob.edit("src/billing.py", "return amount * rate", "return round(amount * rate, 2)")
    assert "alice" in pre["hookSpecificOutput"]["permissionDecisionReason"]  # held back once, retried


def test_gemini_is_denied_by_an_exclusive_claim_and_told_why(team):
    alice, bob, _ = team
    assert alice.cli("claim", "src/core.py", "--exclusive", "--reason", "rewriting the runner") == 0
    base = {"session_id": "gem-1", "cwd": str(bob.repo)}
    hook(bob, "gemini", "SessionStart", {**base, "source": "startup"})
    call = {
        **base,
        "tool_name": "replace",
        "tool_input": {"file_path": str(bob.repo / "src" / "core.py"), "old_string": "return 1", "new_string": "2"},
    }
    out = hook(bob, "gemini", "BeforeTool", call)
    assert out["decision"] == "deny"
    assert "alice" in out["reason"]
    assert sessions_by_agent(bob)["gemini"]["member_name"] == "bob"
    assert hook(bob, "gemini", "Notification", base) is None  # not ours: silent


def test_cursor_records_file_edits_and_prompts(team):
    alice, _, _ = team
    base = {"conversation_id": "conv-1", "generation_id": "g1", "workspace_roots": [str(alice.repo)]}
    out = hook(alice, "cursor", "sessionStart", {**base, "hook_event_name": "sessionStart"})
    assert "Ensemble team briefing" in out["additional_context"]
    assert hook(alice, "cursor", "beforeSubmitPrompt", {**base, "prompt": "Format invoices with separators"}) == {
        "continue": True
    }
    path = alice.repo / "src" / "billing.py"
    path.write_text(path.read_text().replace('f"{total:.2f}"', 'f"{total:,.2f}"'))
    edits = [{"old_string": 'f"{total:.2f}"', "new_string": 'f"{total:,.2f}"'}]
    hook(alice, "cursor", "afterFileEdit", {**base, "file_path": str(path), "edits": edits})
    edit = alice.client().file_history("src/billing.py")["recent_edits"][0]
    assert edit["symbols"] == ["format_invoice"]
    (intent,) = [i for i in alice.client().list_intents() if i["member_name"] == "alice"]
    assert intent["implicit"]
    assert intent["title"] == "Format invoices with separators"
    assert sessions_by_agent(alice)["cursor"]["focus"] == "Format invoices with separators"


def test_run_gives_a_hookless_agent_a_session_for_as_long_as_it_runs(team):
    alice, _, _ = team
    alice.activate()
    cfg = load_config(str(alice.repo))
    client = Client.from_config(cfg)
    seen: list[dict[str, Any]] = []
    real_popen = wrap.subprocess.Popen

    def capture(argv, **kw):  # the moment the agent starts: what do teammates see?
        seen.extend(client.status()["sessions"])
        return real_popen(argv, **kw)

    argv = [sys.executable, "-c", "import sys; sys.exit(3)", "--message", "add a size formatter"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(wrap.subprocess, "Popen", capture)
        rc = wrap.run(cfg, argv, client=client, beat=0.05, settle=0)
    assert rc == 3
    (running,) = [s for s in seen if s["agent"] == "other"]
    assert (running["member_name"], running["focus"], running["status"]) == ("alice", "add a size formatter", "active")
    assert not [s for s in client.status()["sessions"] if s["agent"] == "other"]  # ended with the command


def test_agent_names_and_focus_from_the_command_line():
    assert wrap.agent_of(["/usr/local/bin/aider", "--yes"]) == "aider"
    assert wrap.agent_of(["python", "x.py"]) == "other"
    assert wrap.focus_of(["aider", "--message", "add max_size"]) == "add max_size"
    assert wrap.focus_of(["aider"]) is None
