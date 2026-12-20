"""End-to-end tests for the ``ensemble`` CLI against a real server (see ``live_team``)."""

from __future__ import annotations

import json
import re
import subprocess
import sys

import pytest

from ensemble import cli
from ensemble.client import cred_key, load_config
from ensemble.integrations.claude_code import installer
from support.live_team import ENV_VARS, HAS_GIT, make_team, running_server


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


# --------------------------------------------------------------------------- parser


def test_parser_exposes_every_documented_command():
    parser = cli.build_parser()
    choices = next(a for a in parser._actions if a.dest == "command").choices
    assert set(choices) == {
        "serve", "init", "join", "install", "uninstall", "doctor", "dashboard", "status", "who", "intents",
        "inbox", "decisions", "claim", "release", "intent", "intent-done", "msg", "decide", "check", "settings",
        "daemon", "statusline", "conflicts", "hook", "mcp", "token", "revoke", "join-code",
    }  # fmt: skip


def test_python_dash_m_ensemble_runs_the_cli():
    result = subprocess.run(
        [sys.executable, "-m", "ensemble", "--version"], check=False, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0
    assert result.stdout.startswith("ensemble ")


def test_commands_needing_a_project_explain_how_to_get_one(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home"))
    assert cli.main(["status"]) == 2
    assert "ensemble join" in capsys.readouterr().err


# --------------------------------------------------------------------------- init / join


def test_init_and_join_write_config_and_credentials(team, server):
    alice, bob, pid = team
    for m in (alice, bob):
        assert json.loads((m.repo / ".ensemble" / "config.json").read_text()) == {"server": server, "project_id": pid}
        creds_file = m.home / "ensemble" / "credentials.json"
        entry = json.loads(creds_file.read_text())[cred_key(server, pid)]
        assert entry["member"] == m.name
        assert entry["token"]
        assert entry["prefs"] == {"share_prompts": True}
        assert creds_file.stat().st_mode & 0o777 == 0o600
    assert alice.client().me()["member"]["role"] == "admin"
    assert bob.client().me()["member"]["role"] == "member"


def test_join_refuses_to_repoint_existing_config(team, server, capsys):
    alice, _, _ = team
    assert alice.cli("join", server, "--project", "prj_other", "--code", "x", "--name", "zed") == 2
    assert "invalid project or join code" in capsys.readouterr().err


# --------------------------------------------------------------------------- install


def test_install_is_idempotent_and_preserves_foreign_hooks(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    claude = tmp_path / ".claude"
    claude.mkdir()
    foreign = {"matcher": "Bash", "hooks": [{"type": "command", "command": "./lint.sh"}]}
    (claude / "settings.json").write_text(json.dumps({"model": "opus", "hooks": {"PreToolUse": [foreign]}}))
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))

    assert cli.main(["install"]) == 0
    assert "Installed 6 Claude Code hooks" in capsys.readouterr().out
    first = (claude / "settings.json").read_text()
    assert cli.main(["install"]) == 0
    assert "Updated 6 Claude Code hooks" in capsys.readouterr().out
    assert (claude / "settings.json").read_text() == first

    settings = json.loads(first)
    assert settings["model"] == "opus"
    assert foreign in settings["hooks"]["PreToolUse"]
    for spec in installer.HOOK_SPECS:
        groups = settings["hooks"][spec.claude_event]
        ours = [h for g in groups for h in g["hooks"] if "ensemble hook" in h["command"]]
        assert ours == [{"type": "command", "command": f"ensemble hook {spec.event}", "timeout": spec.timeout}]
    pre = [g for g in settings["hooks"]["PreToolUse"] if g is not foreign and g.get("matcher") != "Bash"]
    assert pre[0]["matcher"] == "Edit|Write|MultiEdit|NotebookEdit"
    mcp = json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]
    assert mcp == {"other": {"command": "x"}, "ensemble": {"command": "ensemble", "args": ["mcp"]}}

    # switching to local scope moves our hooks, never duplicating them
    assert cli.main(["install", "--scope", "local"]) == 0
    assert "Removed Ensemble hooks from .claude/settings.json" in capsys.readouterr().out
    local = json.loads((claude / "settings.local.json").read_text())
    assert sys.executable in local["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert json.loads((claude / "settings.json").read_text()) == {"model": "opus", "hooks": {"PreToolUse": [foreign]}}

    assert cli.main(["uninstall"]) == 0
    assert "hooks" not in json.loads((claude / "settings.local.json").read_text())
    assert json.loads((tmp_path / ".mcp.json").read_text()) == {"mcpServers": {"other": {"command": "x"}}}
    capsys.readouterr()
    assert cli.main(["uninstall"]) == 0
    assert "Nothing to remove." in capsys.readouterr().out


def test_install_reports_invalid_settings_json(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text("{not json")
    assert cli.main(["install"]) == 2
    assert "is not valid JSON" in capsys.readouterr().err
    assert (tmp_path / ".claude" / "settings.json").read_text() == "{not json"


# --------------------------------------------------------------------------- check


def test_check_exit_codes(team, capsys):
    alice, bob, _ = team
    assert alice.cli("claim", "src/core.py", "--exclusive", "--reason", "runner rewrite") == 0
    capsys.readouterr()

    assert bob.cli("check", "src/core.py") == 1
    assert "alice" in capsys.readouterr().out
    assert bob.cli("check", "src/billing.py") == 0
    assert alice.cli("check", "src/core.py") == 0  # your own claim never blocks you
    capsys.readouterr()

    assert bob.cli("check", "--json", "src/core.py", "src/billing.py") == 1
    data = json.loads(capsys.readouterr().out)
    assert data["denied"] == ["src/core.py"]
    assert data["results"]["src/billing.py"]["decision"] == "allow"

    if HAS_GIT:
        assert bob.cli("check") == 0  # clean tree
        (bob.repo / "src" / "core.py").write_text("def run():\n    return 2\n")
        assert bob.cli("check", "--quiet") == 1
        subprocess.run(["git", "add", "src/core.py"], cwd=bob.repo, check=True)
        assert bob.cli("check", "--staged") == 1


def test_paths_are_resolved_from_a_subdirectory(team, monkeypatch, capsys):
    alice, bob, _ = team
    assert alice.cli("claim", "src/core.py", "--exclusive") == 0
    bob.activate()
    monkeypatch.chdir(bob.repo / "src")
    assert cli.main(["check", "core.py"]) == 1
    assert "src/core.py" in capsys.readouterr().out


# --------------------------------------------------------------------------- team commands


def test_cli_team_commands(team, capsys):
    alice, bob, _ = team
    assert alice.cli("intent", "Switch money to Decimal", "--scope", "src/billing.py", "--claim", "soft") == 0
    match = re.search(r"Intent (int_\w+)", capsys.readouterr().out)
    assert match
    intent_id = match.group(1)
    assert bob.cli("decide", "All money is Decimal", "--body", "No floats.", "--tag", "money") == 0
    assert alice.cli("status") == 0
    out = capsys.readouterr().out
    assert "Switch money to Decimal" in out
    assert "src/billing.py" in out
    assert "All money is Decimal" in out
    assert alice.cli("who", "src/billing.py") == 0
    assert "alice" in capsys.readouterr().out
    assert alice.cli("inbox") == 0
    assert "New team decision by bob" in capsys.readouterr().out
    assert alice.cli("decisions", "--json") == 0
    assert [d["title"] for d in json.loads(capsys.readouterr().out)] == ["All money is Decimal"]
    assert alice.cli("intent-done", intent_id, "--note", "billing uses Decimal now") == 0
    capsys.readouterr()
    assert alice.cli("intents", "--json") == 0
    assert json.loads(capsys.readouterr().out) == []
    assert alice.cli("claim", "docs/**") == 0
    capsys.readouterr()
    assert alice.cli("release", "--all-mine") == 0
    assert "Released 1 claim" in capsys.readouterr().out
    assert alice.cli("release", "--all-mine") == 0
    assert "You hold no active claims." in capsys.readouterr().out
    assert bob.cli("msg", "alice", "hello") == 0
    assert "Sent to 1 member(s)" in capsys.readouterr().out
    assert bob.cli("settings", "--policy", "strict") == 2  # members cannot change settings
    assert "admin role required" in capsys.readouterr().err
    assert alice.cli("settings", "--policy", "strict", "--json") == 0
    assert json.loads(capsys.readouterr().out)["policy"] == "strict"
    assert alice.cli("doctor") == 1  # hooks not installed yet
    out = capsys.readouterr().out
    assert "token valid" in out
    assert "Claude Code hooks not installed" in out
    assert alice.cli("install", "--scope", "local") == 0
    capsys.readouterr()
    assert alice.cli("doctor") == 0
    assert "Claude Code hooks (local: 6/6 events)" in capsys.readouterr().out
    assert alice.cli("dashboard", "--no-open") == 0
    assert "#project=" in capsys.readouterr().out


def test_token_rotation_saves_the_new_token_and_revoke_locks_a_member_out(team, capsys):
    alice, bob, _ = team  # alice is the project admin
    old = load_config(str(bob.repo)).token
    assert bob.cli("token", "rotate") == 0
    assert "old one no longer works" in capsys.readouterr().out
    assert load_config(str(bob.repo)).token != old
    assert bob.cli("status") == 0  # the saved token works

    assert bob.cli("revoke", "alice") == 2  # members can't revoke (error exit)
    capsys.readouterr()
    assert alice.cli("revoke", "bob") == 0
    assert "revoked bob" in capsys.readouterr().out
    assert bob.cli("status") == 2  # token rejected
    assert alice.cli("join-code", "rotate") == 0
    assert "new join code" in capsys.readouterr().out
