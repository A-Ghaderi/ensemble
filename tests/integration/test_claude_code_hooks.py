"""Tests for the Claude Code hook handlers: pure helpers, then the full lifecycle against a real server."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time

import pytest

from ensemble.client import cred_key, save_credentials
from ensemble.integrations.claude_code import hooks
from ensemble.integrations.claude_code.events import CLAUDE_EVENTS, HOOK_EVENTS
from support.live_team import ENV_VARS, Member, free_port, make_team, running_server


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


def context_of(out: dict | None) -> str:
    """What the agent was told: added context, or the reason an edit was held back or blocked."""
    assert out is not None, "expected hook output"
    said = out["hookSpecificOutput"]
    return said.get("additionalContext") or said["permissionDecisionReason"]


# --------------------------------------------------------------------------- pure helpers


def test_every_event_has_a_handler_and_a_claude_name():
    assert set(hooks.HANDLERS) == set(HOOK_EVENTS) == set(CLAUDE_EVENTS)


def test_context_output_is_clipped_and_empty_text_is_silent():
    assert hooks.context_output("user-prompt-submit", "  \n") is None
    out = hooks.context_output("post-tool-use", "x" * (hooks.MAX_CONTEXT + 100))
    assert out is not None
    inner = out["hookSpecificOutput"]
    assert inner["hookEventName"] == "PostToolUse"
    assert len(inner["additionalContext"]) == hooks.MAX_CONTEXT
    assert inner["additionalContext"].endswith("…(truncated)")


def test_deny_output_shape():
    assert hooks.deny_output("no") == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "no",
        }
    }


def test_format_notifications_is_compact():
    notes = [
        {"severity": "info", "title": "Message from bob", "body": "please\n  ping me"},
        {"severity": "high", "title": "Overlap", "body": "x" * 1000},
        {"title": "No body"},
    ]
    text = hooks.format_notifications(notes)
    lines = text.splitlines()
    assert lines[0] == "[Ensemble] Team updates:"
    assert lines[1] == "- Message from bob: please ping me"
    assert lines[2].startswith("- (high) Overlap: ")
    assert len(lines[2]) == len("- (high) Overlap: ") + 400
    assert lines[3] == "- No body"
    assert hooks.format_notifications([]) == ""


@pytest.mark.parametrize(
    ("response", "failed"),
    [
        ({"success": True}, False),
        ({"success": False}, True),
        ({"error": "old_string not found"}, True),
        ({"is_error": True}, True),
        ("Error: file not found", True),
        ("ok", False),
        (None, False),
    ],
)
def test_tool_failed(response, failed):
    assert hooks.tool_failed(response) is failed


def test_parse_payload_tolerates_garbage_shapes():
    assert hooks.parse_payload("") == {}
    assert hooks.parse_payload("[1, 2]") == {}
    assert hooks.parse_payload('{"cwd": "/x"}') == {"cwd": "/x"}


# --------------------------------------------------------------------------- lifecycle


def test_full_hook_lifecycle(team, capsys):
    alice, bob, _ = team

    briefing = context_of(alice.hook("session-start", {"source": "startup"}))
    assert "Ensemble team briefing" in briefing
    assert "alice" in briefing
    assert "alice" in context_of(bob.hook("session-start", {"source": "startup"}))  # bob sees alice

    # alice edits compute_tax: nothing in the way, so the pre hook is silent
    pre, post = alice.edit("src/billing.py", "rate = 0.2", "rate = Decimal('0.2')")
    assert pre is None
    assert post is None
    history = alice.client().file_history("src/billing.py")
    assert history["recent_edits"][0]["symbols"] == ["compute_tax"]
    assert history["recent_edits"][0]["member_name"] == "alice"

    # bob touching the same function gets a precise heads-up (but is not blocked)
    pre, _ = bob.edit("src/billing.py", "return amount * rate", "return round(amount * rate, 2)")
    ctx = context_of(pre)
    # held back once, so the warning comes before the edit; the agent's retry went through
    assert hooks.HOLD_NOTE in pre["hookSpecificOutput"]["permissionDecisionReason"]
    assert "round(amount * rate, 2)" in (bob.repo / "src" / "billing.py").read_text()
    assert pre["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert "alice" in ctx
    assert "src/billing.py" in ctx

    # alice's next edit reports bob's change as a team update
    _, post = alice.edit("src/billing.py", 'return f"{total:.2f}"', 'return f"{total:,.2f}"')
    assert "[Ensemble] Team updates:" in context_of(post)
    assert "bob" in context_of(post)

    # an exclusive claim blocks the other member's edit
    assert alice.cli("claim", "src/core.py", "--exclusive", "--reason", "rewriting the runner") == 0
    pre, post = bob.edit("src/core.py", "return 1", "return 2")
    out = pre["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    assert post is None
    assert "alice" in out["permissionDecisionReason"]
    assert "blocked" in out["permissionDecisionReason"]
    assert (bob.repo / "src" / "core.py").read_text() == "def run():\n    return 1\n"

    # messages are delivered into the next prompt, exactly once; the prompt becomes the focus
    assert bob.cli("msg", "alice", "please", "ping", "me", "before", "merging") == 0
    prompt = {"prompt": "Refactor the invoice totals to use Decimal everywhere"}
    ctx = context_of(alice.hook("user-prompt-submit", prompt))
    assert "Message from bob" in ctx
    assert "please ping me before merging" in ctx
    assert alice.hook("user-prompt-submit", {"prompt": "ok"}) is None
    sessions = {s["member_name"]: s for s in alice.client().status()["sessions"]}
    assert sessions["alice"]["focus"] == prompt["prompt"]

    alice.hook("stop")
    assert {s["member_name"]: s for s in alice.client().status()["sessions"]}["alice"]["status"] == "idle"

    # session end releases alice's auto claims (but not her manual claim) and drops the cache
    claims = alice.client().list_claims()
    assert any(c["member_name"] == "alice" and c["source"] == "auto" for c in claims)
    assert alice.hook("session-end", {"reason": "exit"}) is None
    claims = alice.client().list_claims()
    assert not any(c["member_name"] == "alice" and c["source"] == "auto" for c in claims)
    assert any(c["member_name"] == "alice" and c["pattern"] == "src/core.py" for c in claims)
    assert not list((alice.home / "ensemble" / "sessions").glob("*.json"))
    capsys.readouterr()


def test_an_agent_that_declares_nothing_still_shows_its_work(team):
    """The prompt and the edit become an inferred intent, with the edited function's signature only."""
    alice, bob, _ = team
    alice.hook("user-prompt-submit", {"prompt": "Use Decimal for the tax computation"})
    alice.edit("src/billing.py", "rate = 0.2", "rate = Decimal('0.2')")
    (intent,) = [i for i in alice.client().list_intents() if i["member_name"] == "alice"]
    assert intent["implicit"] is True
    assert intent["title"] == "Use Decimal for the tax computation"
    assert intent["scope"] == ["src/billing.py"]
    assert intent["signatures"] == ["def compute_tax(amount)"]  # no body: not even the changed line
    briefing = context_of(bob.hook("session-start", {"source": "startup"}))
    assert "inferred" in briefing
    assert "Use Decimal for the tax computation" in briefing


def test_a_checkout_without_the_mcp_server_is_told_the_commands_instead(team):
    """The server's texts name its MCP tools (`send_message`, …): set up with --no-mcp, the briefing maps
    them to the CLI, and only there."""
    from ensemble.integrations.claude_code import installer

    alice, bob, _ = team
    subprocess.run(["git", "init", "-q"], cwd=alice.repo, check=True, capture_output=True)
    assert hooks.CLI_TOOLS not in context_of(alice.hook("session-start", {"source": "startup"}))
    installer.set_mcp_wanted(str(alice.repo), False)
    assert hooks.CLI_TOOLS in context_of(alice.hook("session-start", {"source": "startup"}))
    assert hooks.CLI_TOOLS not in context_of(bob.hook("session-start", {"source": "startup"}))
    installer.set_mcp_wanted(str(alice.repo), True)
    assert hooks.CLI_TOOLS not in context_of(alice.hook("session-start", {"source": "startup"}))


def test_an_agent_that_declares_from_its_shell_is_not_warned_about_its_own_edit(team, monkeypatch):
    """`ensemble intent` said nothing of the agent's session, so with --no-mcp the agent heard that its
    "other agent session" changed the file it had just edited, and its work was listed twice."""
    alice, bob, _ = team
    alice.hook("session-start", {"source": "startup"})
    alice.hook("user-prompt-submit", {"prompt": "Use Decimal for the tax computation in billing"})
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-alice")
    assert alice.cli("intent", "Use Decimal", "--scope", "src/billing.py", "--claim", "soft") == 0
    _, post = alice.edit("src/billing.py", "def compute_tax(amount)", "def compute_tax(amount, rate=1)")
    prompt = alice.hook("user-prompt-submit", {"prompt": "Now go on with the rest of this task"})
    assert "Your other agent session" not in json.dumps([post, prompt])

    status = alice.client().status()
    (intent,) = status["intents"]  # not an inferred one beside it
    (session,) = status["sessions"]
    assert intent["session_id"] == session["id"]
    assert {c["session_id"] for c in status["claims"]} == {session["id"]}
    # and a teammate is still warned
    bob.hook("session-start", {"source": "startup"})
    pre, _ = bob.edit("src/billing.py", "def compute_tax(amount)", "def compute_tax(total)")
    assert "alice" in json.dumps(pre)


def test_the_cli_acts_for_a_session_only_in_that_agents_shell(team, monkeypatch):
    from ensemble.cli.context import agent_session, require_project
    from ensemble.integrations.claude_code.sessions import SessionCache

    alice, bob, _ = team
    alice.hook("session-start", {"source": "startup"}, claude_session="one")
    alice.hook("session-start", {"source": "startup"}, claude_session="two")
    project = require_project()
    one, two = (SessionCache(project.cfg, name).load() for name in ("one", "two"))
    assert one != two
    assert agent_session(project) is None  # a person's terminal
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "one")
    assert agent_session(project) == one
    monkeypatch.setenv("CODEX_SESSION_ID", "two")  # Codex, started by that Claude Code
    assert agent_session(project) == two
    monkeypatch.delenv("CODEX_SESSION_ID")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "of another repository")
    assert agent_session(project) is None  # never a guess at another agent's
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    monkeypatch.delenv("CLAUDECODE")
    monkeypatch.setenv("GEMINI_CLI", "1")  # sets no id: the checkout's latest session, as over MCP
    assert agent_session(project) in (one, two)
    bob.activate()
    assert agent_session(require_project()) is None  # no session there

    # a session the server has forgotten: the command still works, as the member's
    alice.activate()
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "gone")
    SessionCache(project.cfg, "gone").store("ses_gone")
    assert alice.cli("intent", "Tidy up", "--scope", "src/core.py") == 0
    assert alice.client().list_intents()[0]["session_id"] is None


def test_an_agents_inbox_leaves_the_other_sessions_updates(team, monkeypatch, capsys):
    alice, bob, _ = team
    for name in ("claude-alice", "two"):
        alice.hook("session-start", {"source": "startup"}, claude_session=name)
    alice.edit("src/billing.py", "def compute_tax(amount)", "def compute_tax(amount, rate=1)")
    bob.hook("session-start", {"source": "startup"})
    bob.edit("src/billing.py", "def compute_tax(amount)", "def compute_tax(total)")  # news for claude-alice only
    assert bob.cli("msg", "alice", "tax rates changed") == 0
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "two")
    capsys.readouterr()
    assert alice.cli("inbox") == 0
    said = capsys.readouterr().out
    assert "tax rates changed" in said
    assert "billing.py" not in said
    told = alice.hook("user-prompt-submit", {"prompt": "go on"}, claude_session="claude-alice")
    assert "changed `src/billing.py`" in context_of(told)


def test_cursor_without_the_mcp_server_is_told_to_read_its_inbox(team):
    from ensemble.client import load_config
    from ensemble.integrations.claude_code import installer

    alice, _, _ = team
    alice.activate()
    installer.set_mcp_wanted(str(alice.repo), False)
    for agent, told in (("cursor", True), ("claude-code", False)):
        ctx = hooks.HookContext.create(
            "session-start", {"session_id": agent, "cwd": str(alice.repo)}, load_config(str(alice.repo)), agent
        )
        assert (hooks.CURSOR_UPDATES in context_of(hooks.on_session_start(ctx))) is told


def test_pre_tool_use_ignores_paths_outside_repo_and_git_dir(team, tmp_path):
    alice, _, _ = team
    for path in (tmp_path / "elsewhere.py", alice.repo / ".git" / "config"):
        payload = {"tool_name": "Write", "tool_input": {"file_path": str(path), "content": "x"}}
        assert alice.hook("pre-tool-use", payload) is None
    payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    assert alice.hook("pre-tool-use", payload) is None


def test_a_shell_command_that_writes_a_teammates_file_is_checked_first(team):
    """`sed -i` and redirects edit files too: checked before they run, like the edit tools."""
    alice, bob, _ = team
    alice.edit("src/billing.py", "rate = 0.2", "rate = Decimal('0.2')")
    sed = {"tool_name": "Bash", "tool_input": {"command": "sed -i 's/amount \\* rate/amount*rate/' src/billing.py"}}
    ctx = context_of(bob.hook("pre-tool-use", sed))
    assert "alice" in ctx
    assert "src/billing.py" in ctx
    # nothing it writes is a file in the repo, or nothing at all: silent
    for command in ("pytest -q > /tmp/out.txt 2>&1", "echo x > brand-new.txt", "git log --oneline | head", "ls"):
        assert bob.hook("pre-tool-use", {"tool_name": "Bash", "tool_input": {"command": command}}) is None


def test_a_shell_edit_is_recorded_by_the_session_that_ran_it(team, tmp_path, monkeypatch):
    """Codex edits through the shell as often as not: the change is this session's edit, with the
    definition it touched, not something the file watcher saw later."""
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    _, bob, _ = team
    bob.hook("session-start")
    command = "sed -i.bak 's/return 1/return 2/' src/core.py"
    call = {"tool_name": "Bash", "tool_input": {"command": command}, "tool_use_id": "call_42"}
    assert bob.hook("pre-tool-use", call) is None  # nothing to warn about
    path = bob.repo / "src" / "core.py"
    path.write_text(path.read_text().replace("return 1", "return 2"))  # what the command did
    bob.hook("post-tool-use", {**call, "tool_response": {"stdout": ""}})
    (edit,) = bob.client().file_history("src/core.py")["recent_edits"]
    assert edit["member_name"] == "bob"
    assert edit["tool"] == "Bash"
    assert edit["symbols"] == ["run"]
    assert edit["session_id"]
    assert not list((tmp_path / f"ensemble-{os.getuid()}" / "shell").iterdir())  # the copy is gone
    # a command that turned out not to change the file records nothing
    bob.hook("pre-tool-use", {**call, "tool_use_id": "call_43"})
    bob.hook("post-tool-use", {**call, "tool_use_id": "call_43", "tool_response": {"stdout": ""}})
    assert len(bob.client().file_history("src/core.py")["recent_edits"]) == 1


def test_resolving_a_conflict_is_recorded_but_alarms_nobody(team):
    alice, bob, _ = team
    alice.hook("session-start")
    alice.edit("src/core.py", "return 1", "return 3")
    bob.hook("session-start")
    path = bob.repo / "src" / "core.py"
    conflicted = "def run():\n<<<<<<< HEAD\n    return 2\n=======\n    return 3\n>>>>>>> alice\n"
    path.write_text(conflicted)  # what `git pull` left
    before = len(alice.client().notifications(include_delivered=True))
    bob.edit("src/core.py", conflicted[len("def run():\n") :], "    return 3\n")
    edits = alice.client().file_history("src/core.py")["recent_edits"]
    assert edits[0]["member_name"] == "bob"  # recorded
    assert len(alice.client().notifications(include_delivered=True)) == before  # alice wasn't alarmed
    bob.edit("src/core.py", "return 3", "return 4")  # an ordinary edit of her function afterwards: told
    assert len(alice.client().notifications(include_delivered=True)) > before


def test_merging_is_told_by_markers_or_by_gits_state(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert hooks.merging(str(tmp_path), "<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> b\n")
    assert not hooks.merging(str(tmp_path), "x = 1\n")
    (tmp_path / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")
    assert hooks.merging(str(tmp_path), "x = 1\n")


def test_a_shell_command_that_writes_nothing_skips_the_hook_machinery(monkeypatch):
    from ensemble.integrations.claude_code import entry

    payload = {"tool_name": "Bash", "tool_input": {"command": "pytest -q 2>&1 | tail -5"}, "cwd": "/nowhere"}
    assert entry.writes_nothing("pre-tool-use", payload)
    assert not entry.writes_nothing("pre-tool-use", {**payload, "tool_input": {"command": "sed -i s/a/b/ x.py"}})
    assert not entry.writes_nothing("pre-tool-use", {"tool_name": "Edit", "tool_input": {}})
    monkeypatch.setitem(sys.modules, "ensemble.integrations.claude_code.hooks", None)  # importing it would fail
    stdout = io.StringIO()
    assert entry.main("pre-tool-use", io.StringIO(json.dumps(payload)), stdout) == 0
    assert stdout.getvalue() == ""


def test_stale_cached_session_is_re_registered(team):
    alice, _, _ = team
    alice.hook("session-start")
    cache = next((alice.home / "ensemble" / "sessions").glob("*.json"))
    cache.write_text(json.dumps({"session_id": "ses_gone"}))
    assert alice.hook("user-prompt-submit", {"prompt": "Investigate flaky checkout tests"}) is None
    sid = json.loads(cache.read_text())["session_id"]
    assert sid != "ses_gone"
    assert any(s["id"] == sid for s in alice.client().status()["sessions"])


def test_post_tool_use_skips_failed_tools(team):
    alice, _, _ = team
    path = alice.repo / "src" / "core.py"
    payload = {
        "tool_name": "Edit",
        "tool_input": {"file_path": str(path), "old_string": "1", "new_string": "2"},
        "tool_response": {"success": False, "error": "old_string not found"},
    }
    assert alice.hook("post-tool-use", payload) is None
    assert alice.client().file_history("src/core.py")["recent_edits"] == []


def test_debug_log_records_each_invocation(team, monkeypatch):
    alice, _, _ = team
    monkeypatch.setenv("ENSEMBLE_DEBUG", "1")
    alice.hook("stop")
    log = (alice.home / "ensemble" / "hook.log").read_text()
    assert "stop: no output in" in log


# --------------------------------------------------------------------------- failure modes


@pytest.fixture
def offline_repo(tmp_path, monkeypatch):
    """A configured repo whose server is not running."""
    server = f"http://127.0.0.1:{free_port()}"
    repo = tmp_path / "repo"
    (repo / ".ensemble").mkdir(parents=True)
    (repo / ".ensemble" / "config.json").write_text(json.dumps({"server": server, "project_id": "prj_x"}))
    member = Member("carol", repo, tmp_path / "home", monkeypatch)
    member.activate()
    save_credentials({cred_key(server, "prj_x"): {"token": "tok", "member": "carol"}})
    return member


def _write_payload(member: Member) -> dict:
    return {"tool_name": "Write", "tool_input": {"file_path": str(member.repo / "a.py"), "content": "x = 1\n"}}


def test_hooks_fail_open_when_server_unreachable(offline_repo):
    started = time.monotonic()
    for event in HOOK_EVENTS:
        assert offline_repo.hook(event, {**_write_payload(offline_repo), "prompt": "hello world, refactor x"}) is None
    assert time.monotonic() - started < 10


def test_fail_closed_mode_denies_edits(offline_repo, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_FAIL_MODE", "closed")
    out = offline_repo.hook("pre-tool-use", _write_payload(offline_repo))["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    assert "unreachable" in out["permissionDecisionReason"]
    assert offline_repo.hook("user-prompt-submit", {"prompt": "something long enough"}) is None


def test_hooks_are_silent_without_config_or_with_garbage_input(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home"))
    for stdin in ("not json", "", json.dumps({"cwd": str(tmp_path), "session_id": "x"})):
        stdout = io.StringIO()
        assert hooks.main("pre-tool-use", io.StringIO(stdin), stdout) == 0
        assert stdout.getvalue() == ""
    assert hooks.main("no-such-event", io.StringIO("{}"), io.StringIO()) == 0


def test_hook_runs_as_a_real_process(team):
    alice, bob, _ = team
    alice.cli("claim", "src/core.py", "--exclusive")
    bob.activate()

    def run(rel: str) -> subprocess.CompletedProcess:
        tool_input = {"file_path": str(bob.repo / rel), "old_string": "return 1", "new_string": "return 3"}
        payload = {
            "session_id": "proc-1",
            "cwd": str(bob.repo),
            "hook_event_name": "PreToolUse",
            "tool_name": "Edit",
            "tool_input": tool_input,
        }
        return subprocess.run(
            [sys.executable, "-m", "ensemble", "hook", "pre-tool-use"],
            check=False,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=dict(os.environ),
            timeout=30,
        )

    allowed = run("src/billing.py")
    assert allowed.returncode == 0
    assert allowed.stdout == ""
    assert allowed.stderr == ""
    denied = run("src/core.py")
    assert denied.returncode == 0
    assert denied.stderr == ""
    assert json.loads(denied.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_credentials_in_a_prompt_never_leave_the_machine(team, monkeypatch):
    from ensemble.client.api import Client

    alice, _, _ = team
    alice.hook("session-start")
    sent: list[dict] = []
    real = Client.heartbeat

    def spy(self, session_id, **body):
        sent.append(body)
        return real(self, session_id, **body)

    monkeypatch.setattr(Client, "heartbeat", spy)
    key = "ghp_" + "a1B2c3D4e5" * 4
    alice.hook("user-prompt-submit", {"prompt": f"use my token {key} to call the GitHub API"})
    assert sent, "the prompt hook sent no heartbeat"
    assert key not in sent[-1]["focus"]
    assert "[redacted]" in sent[-1]["focus"]


def test_changing_a_function_a_teammate_calls_tells_them(team):
    alice, bob, _ = team
    bob.edit("src/core.py", "def run():", "from .billing import compute_tax\n\n\ndef run():")
    alice.edit("src/billing.py", "def compute_tax(amount):", "def compute_tax(amount, rate=0.2):")
    notes = [n for n in bob.client().notifications(include_delivered=True) if "interface" in (n.get("ref") or {})]
    assert [n["title"] for n in notes] == ["alice is changing the interface of `compute_tax` in `src/billing.py`"]
    assert "`def compute_tax(amount)` becomes `def compute_tax(amount, rate=0.2)`" in notes[0]["body"]


def test_an_edit_is_held_back_at_most_once_per_file_and_session(team):
    """From a sweep: a shell edit was held with "medium", the agent's retry with the edit tool got a sharper
    "high, same code" warning and was held again. The sharper warning is shown, not held."""
    alice, bob, _ = team
    alice.hook("session-start")
    alice.edit("src/billing.py", "rate = 0.2", "rate = Decimal('0.2')")
    bob.hook("session-start")
    sed = {"tool_name": "Bash", "tool_input": {"command": "sed -i 's/x/y/' src/billing.py"}, "tool_use_id": "c1"}
    first = bob.hook("pre-tool-use", sed)
    assert first["hookSpecificOutput"]["permissionDecision"] == "deny"  # held, once
    tool_input = {
        "file_path": str(bob.repo / "src" / "billing.py"),
        "old_string": "rate = 0.2",
        "new_string": "rate = 0.25",
    }
    sharper = bob.hook("pre-tool-use", {"tool_name": "Edit", "tool_input": tool_input, "tool_use_id": "c2"})
    assert sharper is not None
    assert "permissionDecision" not in sharper["hookSpecificOutput"]  # shown, not held again
    assert "alice" in sharper["hookSpecificOutput"]["additionalContext"]


@pytest.mark.parametrize(
    ("severities", "held"),
    [(["high"], True), (["medium"], True), (["low", "medium"], True), (["low"], False), ([], False)],
)
def test_only_medium_and_high_warnings_hold_an_edit_back(severities, held, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_HOLD", raising=False)
    result = {"decision": "warn", "conflicts": [{"severity": s} for s in severities]}
    assert hooks.holds(result) is held
    monkeypatch.setenv("ENSEMBLE_HOLD", "off")  # the benchmark's comparison arm
    assert hooks.holds(result) is False
