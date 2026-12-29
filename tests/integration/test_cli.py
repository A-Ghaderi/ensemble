"""End-to-end tests for the ``ensemble`` CLI against a real server (see ``live_team``)."""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys

import pytest

from ensemble import cli
from ensemble.cli import app
from ensemble.cli.commands import quickstart
from ensemble.client import Client, cred_key, load_config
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
        "daemon", "statusline", "conflicts", "hook", "mcp", "token", "revoke", "join-code", "up", "down", "deploy",
        "run", "login", "alerts", "plan", "repo", "help", "update", "feedback", "demo", "sync", "mute", "unmute",
        "privacy", "export", "forget", "land", "approvals", "approve", "digest", "report", "panel",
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
        assert entry["prefs"] == {"share_prompts": "task"}
        assert creds_file.stat().st_mode & 0o777 == 0o600
    assert alice.client().me()["member"]["role"] == "admin"
    assert bob.client().me()["member"]["role"] == "member"


def test_join_refuses_to_repoint_existing_config(team, server, capsys):
    alice, _, _ = team
    assert alice.cli("join", server, "--project", "prj_other", "--code", "x", "--name", "zed") == 2
    # refused before reaching the server, so a mismatch can never use up the name (newcomer trial)
    assert "points at" in capsys.readouterr().err
    assert alice.cli("join", server, "--project", "prj_other", "--code", "x", "--name", "zed", "--force") == 2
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
        command, timeout = installer.hook_command(spec.event, "project"), installer.hook_timeout(spec, "project")
        assert ours == [{"type": "command", "command": command, "timeout": timeout}]
        assert command.endswith(installer.launcher(f"hook {spec.event}"))
    pre = [g for g in settings["hooks"]["PreToolUse"] if g is not foreign and g.get("matcher") != "Bash"]
    assert pre[0]["matcher"] == "Edit|Write|MultiEdit|NotebookEdit|Bash"
    mcp = json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]
    assert mcp == {"other": {"command": "x"}, "ensemble": installer.mcp_entry("project")}

    # a local install next to committed hooks leaves the committed files alone
    assert cli.main(["install", "--scope", "local"]) == 0
    assert (claude / "settings.json").read_text() == first
    assert not (claude / "settings.local.json").exists()

    assert cli.main(["uninstall"]) == 0
    assert json.loads((claude / "settings.json").read_text()) == {"model": "opus", "hooks": {"PreToolUse": [foreign]}}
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


def test_privacy_export_and_forget(team, server, capsys):
    _, bob, pid = team
    assert bob.cli("privacy", "--prompts", "off", "--signatures", "off") == 0
    entry = json.loads((bob.home / "ensemble" / "credentials.json").read_text())[cred_key(server, pid)]
    assert entry["prefs"] == {"share_prompts": "off", "share_signatures": False}
    assert "nothing of your prompts" in capsys.readouterr().out

    out_file = bob.repo / "mine.json"
    assert bob.cli("export", "-o", str(out_file)) == 0
    assert json.loads(out_file.read_text())["member"] == "bob"
    assert out_file.stat().st_mode & 0o777 == 0o600
    assert bob.cli("export", "--all") == 2  # admins only
    capsys.readouterr()

    assert bob.cli("forget", "--yes") == 0
    assert "forgotten-" in capsys.readouterr().out
    assert bob.cli("status") == 2  # the old token died with the name


# --------------------------------------------------------------------------- up / down


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.skipif(not HAS_GIT, reason="git not installed")
def test_up_with_the_codex_plugin_writes_only_codexs_mcp_server(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    codex_home = tmp_path / "codex"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text('[plugins."ensemble@ensemble"]\nenabled = true\n')
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    repo = tmp_path / "app"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Ada"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    port = _free_port()
    try:
        assert cli.main(["up", "--port", str(port), "--agents", "codex"]) == 0
        assert "hooks come from the Ensemble plugin" in capsys.readouterr().out
        assert not (repo / ".codex" / "hooks.json").exists()
        assert "[mcp_servers.ensemble]" in (repo / ".codex" / "config.toml").read_text()
        status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True)
        assert status.stdout == ""
    finally:
        cli.main(["down"])


@pytest.mark.skipif(not HAS_GIT, reason="git not installed")
def test_up_without_mcp_gives_no_agent_an_mcp_server_and_remembers_it(tmp_path, monkeypatch, capsys):
    """Claude's plugin directory takes no plugin that adds an undeclared local MCP server (2026-12-24): its
    edition sets up with --no-mcp, and the hooks alone brief and warn."""
    from ensemble.integrations.agents import installer as agents

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    repo = tmp_path / "app"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Ada"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    port = _free_port()
    every = ["codex", "gemini", "cursor"]
    try:
        assert cli.main(["up", "--port", str(port), "--no-mcp", "--agents", ",".join(every)]) == 0
        said = capsys.readouterr().out
        assert "No MCP server (--no-mcp)" in said
        assert "Set up Cursor too (.cursor/hooks.json)" in said  # not .cursor/mcp.json: it isn't written
        assert "ensemble inbox" in said
        assert "enable the `ensemble` server" not in said
        state = installer.inspect(str(repo))
        assert state.hooked
        assert not state.mcp_registered
        assert state.mcp_ready
        assert not (repo / ".mcp.json").exists()
        assert sorted(agents.installed(str(repo))) == sorted(every)
        assert not any(agents.has_mcp(str(repo), agent) for agent in every)
        assert cli.main(["doctor"]) == 0
        assert "no MCP server (set up with --no-mcp)" in capsys.readouterr().out

        assert cli.main(["up", "--port", str(port), "--agents", ",".join(every)]) == 0  # a repair keeps it off
        assert not (repo / ".mcp.json").exists()
        assert not any(agents.has_mcp(str(repo), agent) for agent in every)

        assert cli.main(["up", "--port", str(port), "--mcp", "--agents", ",".join(every)]) == 0
        assert installer.inspect(str(repo)).mcp_registered
        assert all(agents.has_mcp(str(repo), agent) for agent in every)
        assert cli.main(["up", "--port", str(port), "--no-mcp", "--agents", ",".join(every)]) == 0  # and off again
        assert "Removed Ensemble's MCP server" in capsys.readouterr().out
        assert not (repo / ".mcp.json").exists()
        assert not any(agents.has_mcp(str(repo), agent) for agent in every)
        assert sorted(agents.installed(str(repo))) == sorted(every)  # the hooks stay
        status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True)
        assert status.stdout == ""
    finally:
        cli.main(["down"])


@pytest.fixture
def local_repo(tmp_path, monkeypatch):
    """A git repository for `ensemble up`, with its server's data and the user's config in *tmp_path*."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    repo = tmp_path / "app"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Ada"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    yield repo
    cli.main(["down"])


@pytest.mark.skipif(not HAS_GIT, reason="git not installed")
def test_up_without_mcp_says_the_teams_committed_server_stays(local_repo, capsys):
    port = str(_free_port())
    assert cli.main(["up", "--port", port]) == 0
    subprocess.run(["git", "add", "-f", ".mcp.json"], cwd=local_repo, check=True)
    committed = (local_repo / ".mcp.json").read_text()
    for _ in range(2):
        capsys.readouterr()
        assert cli.main(["up", "--port", port, "--no-mcp"]) == 0
        said = capsys.readouterr().out
        assert "Left the team's committed .mcp.json alone" in said
        assert "Removed Ensemble's MCP server" not in said
        assert "no MCP server" not in said
    assert (local_repo / ".mcp.json").read_text() == committed
    assert cli.main(["doctor"]) == 0
    said = capsys.readouterr().out
    assert "the team's committed .mcp.json has it" in said
    assert "no MCP server" not in said


def _alive(pid: int) -> bool:
    with contextlib.suppress(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.skipif(not HAS_GIT or sys.platform == "win32", reason="needs git and POSIX signals")
def test_down_ends_a_server_that_has_a_live_connection(local_repo, tmp_path, capsys):
    """Every daemon and open dashboard holds one: the server waited for them for ever, `down` said
    "Stopped", and the next `up` started a second server on the same database (seen 2026-12-28)."""
    import urllib.request

    assert cli.main(["up", "--port", str(_free_port())]) == 0
    pid = json.loads((tmp_path / "data" / "ensemble" / "server.json").read_text())["pid"]
    client = Client.from_config(load_config(str(local_repo)))
    request = urllib.request.Request(client.stream_url("/inbox/stream"), headers=client.auth_headers())  # noqa: S310
    with urllib.request.urlopen(request, timeout=10) as live:  # noqa: S310 (our own server)
        assert live.readline().startswith(b"retry:")
        assert _alive(pid)
        assert cli.main(["down"]) == 0
        assert not _alive(pid)
    assert "Stopped the local server" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize(
    ("name", "ignored", "stopped"),
    [
        ("ensemble serve", ("SIGTERM",), True),  # as before 0.2.2: waits for its connections until a SIGINT
        ("ensemble serve", ("SIGTERM", "SIGINT"), True),
        ("another program", (), False),  # it got the server's number after a reboot: not ours to stop
    ],
)
def test_down_stops_a_stubborn_server_and_never_another_program(tmp_path, monkeypatch, capsys, name, ignored, stopped):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(quickstart, "STOP_SIGNALS", (("SIGTERM", 0.3), ("SIGINT", 0.5), ("SIGKILL", 5.0)))
    code = "import signal,sys,time\n"
    code += "".join(f"signal.signal(signal.{s}, signal.SIG_IGN)\n" for s in ignored)
    code += "print('up', flush=True)\ntime.sleep(60)"
    proc = subprocess.Popen(
        [sys.executable, "-c", code, *name.split()], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    try:
        assert proc.stdout is not None
        proc.stdout.readline()
        state = tmp_path / "ensemble" / "server.json"
        state.parent.mkdir()
        state.write_text(json.dumps({"pid": proc.pid, "url": "http://127.0.0.1:1"}))
        assert cli.main(["down"]) == 0
        assert _alive(proc.pid) is not stopped
        assert not state.exists()
    finally:
        proc.kill()
        proc.wait()


@pytest.mark.skipif(not HAS_GIT, reason="git not installed")
def test_up_takes_a_plain_repo_to_a_working_project_and_is_idempotent(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    repo = tmp_path / "my-app"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Ada Lovelace"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    port = _free_port()
    try:
        assert cli.main(["up", "--port", str(port), "--agents", "codex"]) == 0
        first = capsys.readouterr().out
        assert "Set up Codex CLI too" in first
        assert "Start your agents (Claude Code, Codex CLI)" in first
        assert (repo / ".codex" / "hooks.json").exists()
        assert "Started a local server" in first
        assert "Created project my-app as ada-lovelace (admin)" in first
        assert "--code " in first  # the join line for other clones
        cfg = load_config(str(repo))
        assert cfg.complete
        assert cfg.member == "ada-lovelace"
        assert installer.inspect(str(repo)).mcp_registered
        assert installer.inspect(str(repo)).hook_events.keys() == {"local"}  # one machine: nothing to commit
        status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True)
        assert status.stdout == ""  # and nothing for git to show
        assert cli.main(["status"]) == 0

        assert cli.main(["up", "--port", str(port)]) == 0  # again: nothing new, same project
        again = capsys.readouterr().out
        assert "Already on Ensemble" in again
        assert "already installed" in again
        assert "--code " not in again  # a repair run doesn't spill the join code into logs again
        assert cli.main(["up", "--port", str(port), "--judge", "off"]) == 0  # restarts the server with it
        assert "Semantic judge: off" in capsys.readouterr().out
        assert json.loads((tmp_path / "data" / "ensemble" / "local.json").read_text())["semantic"] == "off"
        assert cli.main(["status"]) == 0  # the restarted server kept the project
        capsys.readouterr()
        assert "--show-join" in again
        assert cli.main(["up", "--port", str(port), "--show-join"]) == 0
        assert "--code " in capsys.readouterr().out
        assert load_config(str(repo)).project_id == cfg.project_id
        token = (tmp_path / "data" / "ensemble" / "admin_token").stat()
        assert token.st_mode & 0o077 == 0  # the admin token is private

        # a second worktree of the same repo (where parallel agents usually run) joins the same project
        subprocess.run(
            ["git", "commit", "-q", "--allow-empty", "-m", "start"],
            cwd=repo,
            check=True,
            env={**os.environ, "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_EMAIL": "a@x"},
        )
        other = tmp_path / "my-app-2"
        subprocess.run(["git", "worktree", "add", "-q", str(other)], cwd=repo, check=True)
        monkeypatch.chdir(other)
        assert cli.main(["up", "--port", str(port)]) == 0
        joined = capsys.readouterr().out
        assert "Using the project of worktree" in joined
        assert "Already on Ensemble" not in joined
        assert load_config(str(other)).project_id == cfg.project_id
    finally:
        assert cli.main(["down"]) == 0
    assert "Stopped the local server" in capsys.readouterr().out
    assert cli.main(["down"]) == 0
    assert "No local server" in capsys.readouterr().out


def test_up_outside_a_repo_says_what_to_do(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["up"]) == 2
    assert "inside a git repository" in capsys.readouterr().err


def test_up_refuses_a_bad_flag_before_setting_anything_up(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["up", "--agents", "windsurf"]) == 2
    assert "unknown agent" in capsys.readouterr().err
    assert not (tmp_path / ".ensemble").exists()
    assert not (tmp_path / "data").exists()  # no server was started


def test_up_without_the_server_extra_says_how_to_get_it(tmp_path, monkeypatch, capsys):
    """From a clean install with only the `mcp` extra: it brings uvicorn, so `up` used to start a server
    that crashed on importing FastAPI and then blamed the port."""
    from ensemble.cli.commands import quickstart

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(quickstart, "server_extra_installed", lambda: False)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["up", "--agents", "none"]) == 2
    assert "ensemble-agents[server,mcp]" in capsys.readouterr().err


def test_a_missing_mcp_extra_is_reported_not_a_traceback(tmp_path, monkeypatch, capsys):
    """From the newcomer trial: the documented client install lacked the `mcp` extra, so the MCP server
    crashed with a traceback while `doctor` reported everything fine."""
    import importlib.util

    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "mcp" else real(name, *a))
    assert cli.main(["mcp"]) == 2
    assert "ensemble-agents[mcp]" in capsys.readouterr().err
    assert not installer.mcp_importable()

    monkeypatch.chdir(tmp_path)
    assert cli.main(["install"]) == 0
    assert "won't get the ensemble tools" in capsys.readouterr().out
    assert cli.main(["doctor"]) == 1
    assert "✗ MCP server can start" in capsys.readouterr().out


def test_printed_commands_work_without_ensemble_on_path(monkeypatch, tmp_path):
    """From the newcomer trial: `up` told venv users to run `ensemble status`, which their shell can't find."""
    from ensemble.cli import output

    script = tmp_path / "venv" / "bin" / "ensemble"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\n")
    monkeypatch.setattr(output.sys, "argv", [str(script)])
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert output.me() == str(script)
    monkeypatch.setenv("PATH", str(script.parent))
    script.chmod(0o755)
    assert output.me() == "ensemble"
    monkeypatch.setattr(output.sys, "argv", ["/x/ensemble/__main__.py"])
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert output.me().endswith(" -m ensemble")


def test_doctor_says_why_the_mcp_entry_is_missing(tmp_path, monkeypatch, capsys):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    cli.main(["doctor"])
    assert "MCP server entry in .mcp.json (the file is missing)" in capsys.readouterr().out
    (tmp_path / ".mcp.json").write_text('{"mcpServers": {}}')
    cli.main(["doctor"])
    assert "(no `ensemble` server in it)" in capsys.readouterr().out


def test_up_remembers_a_local_model_judge(tmp_path, monkeypatch):
    from ensemble.cli.commands import quickstart
    from ensemble.cli.context import CliError

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    for var in ("ENSEMBLE_SEMANTIC", "ENSEMBLE_JUDGE_URL", "ENSEMBLE_JUDGE_MODEL", "ENSEMBLE_CLAUDE_BIN"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(CliError, match="--judge-url"):
        quickstart.set_judge("openai", "", "qwen3:8b")
    quickstart.set_judge("openai", "http://localhost:11434/v1", "qwen3:8b")
    assert quickstart.server_env() == {
        "ENSEMBLE_SEMANTIC": "openai",
        "ENSEMBLE_JUDGE_URL": "http://localhost:11434/v1",
        "ENSEMBLE_JUDGE_MODEL": "qwen3:8b",
    }
    quickstart.set_judge("off")
    assert quickstart.server_env() == {"ENSEMBLE_SEMANTIC": "off"}


def test_up_sets_up_the_agents_this_machine_has(tmp_path, monkeypatch, capsys, real_agent_detection):
    from ensemble.cli.commands import quickstart
    from ensemble.cli.context import CliError
    from ensemble.integrations.agents import installer as agents

    home = tmp_path / "home"
    (home / ".gemini").mkdir(parents=True)
    which = {"codex": "/bin/codex"}.get
    apps = tmp_path / "Applications"
    assert real_agent_detection(str(home), which=which, apps=str(apps)) == ["codex", "gemini"]
    (apps / "Cursor.app").mkdir(parents=True)
    assert real_agent_detection(str(home), which=which, apps=str(apps)) == ["codex", "gemini", "cursor"]
    monkeypatch.setattr(agents, "detected", lambda *a, **k: ["cursor"])
    assert quickstart.wanted_agents("auto") == ["cursor"]
    assert quickstart.wanted_agents("none") == []
    assert quickstart.wanted_agents("claude-code, codex") == ["codex"]
    assert quickstart.wanted_agents("claude") == []  # always set up: naming it is fine
    with pytest.raises(CliError, match="unknown agent"):
        quickstart.wanted_agents("windsurf")

    repo = tmp_path / "team-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gemini").mkdir()
    (repo / ".gemini" / "settings.json").write_text("{}\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    assert quickstart.set_up_other_agents(str(repo), ["gemini", "cursor"], managed=True) == ["cursor"]
    out = capsys.readouterr().out
    assert ".gemini/settings.json is shared in git" in out  # a team's file: left alone
    assert (repo / ".gemini" / "settings.json").read_text() == "{}\n"
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True)
    assert status.stdout.strip() == "A  .gemini/settings.json"  # cursor's new files are hidden from git
    assert quickstart.set_up_other_agents(str(repo), ["cursor"], managed=True) == ["cursor"]  # already there
    assert "Set up" not in capsys.readouterr().out


def test_help_is_short_and_the_full_list_misses_nothing(capsys):
    assert cli.main([]) == 0  # bare `ensemble`: the overview, not an error
    short = capsys.readouterr().out
    assert "ensemble help --all" in short
    assert len([line for line in short.splitlines() if line.startswith("  ")]) <= 10
    parser = cli.build_parser()
    choices = set(next(a for a in parser._actions if a.dest == "command").choices)
    grouped = [name for _, names in app.GROUPS for name in names]
    assert sorted(grouped) == sorted(choices)  # every command listed exactly once
    assert {name for _, commands in app.OVERVIEW for name, _ in commands} <= choices
    assert cli.main(["help", "--all"]) == 0
    assert "Run by agents and hooks" in capsys.readouterr().out
    assert cli.main(["help", "plan"]) == 0
    assert "--send" in capsys.readouterr().out


def test_installing_for_the_team_takes_its_files_out_of_the_machines_exclude_list(tmp_path, monkeypatch, capsys):
    """From the cloud trial: `ensemble up` had put .mcp.json in .git/info/exclude, so committing the team's
    hooks (`install --scope project`) silently left it out."""
    import subprocess

    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    exclude = tmp_path / ".git" / "info" / "exclude"
    exclude.write_text("# mine\n.mcp.json\n\n# ensemble up (this machine only)\n.ensemble/config.json\n.mcp.json\n")
    assert cli.main(["install", "--scope", "project"]) == 0
    assert "Took .mcp.json out of .git/info/exclude" in capsys.readouterr().out
    assert exclude.read_text() == "# mine\n.mcp.json\n\n# ensemble up (this machine only)\n.ensemble/config.json\n"


def test_uninstall_all_leaves_the_repo_as_it_was_and_keeps_the_teams_files(tmp_path, monkeypatch, capsys):
    import subprocess

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, text=True, check=True).stdout

    monkeypatch.chdir(tmp_path)
    git("init", "-q", "-b", "main")
    (tmp_path / ".ensemble").mkdir()
    (tmp_path / ".ensemble" / "team.json").write_text('{"sync": "git"}\n')
    git("add", ".ensemble/team.json")
    git("-c", "user.name=t", "-c", "user.email=t@x.invalid", "commit", "-qm", "team")
    exclude = tmp_path / ".git" / "info" / "exclude"
    exclude.write_text("# mine\n*.log\n")
    assert cli.main(["install", "--scope", "local"]) == 0
    (tmp_path / ".ensemble" / "config.json").write_text("{}")
    git("config", "--local", installer.PYTHON_KEY, "/usr/bin/python3")
    installer.set_mcp_wanted(str(tmp_path), False)
    with exclude.open("a") as f:
        f.write("\n# ensemble up (this machine only)\n.ensemble/config.json\n.claude/settings.local.json\n.mcp.json\n")
    capsys.readouterr()

    assert cli.main(["uninstall", "--all"]) == 0
    said = capsys.readouterr().out
    assert "Removed .ensemble/config.json" in said
    assert "ensemble down" in said
    assert sorted(p.name for p in (tmp_path / ".ensemble").iterdir()) == ["team.json"]  # the team's, committed
    assert exclude.read_text() == "# mine\n*.log\n"
    for name in (installer.PYTHON_KEY, installer.MCP_KEY):  # a later `up` starts from the defaults
        key = subprocess.run(["git", "config", "--local", "--get", name], cwd=tmp_path, check=False)
        assert key.returncode == 1
    assert git("status", "--porcelain", "--ignored") == ""
