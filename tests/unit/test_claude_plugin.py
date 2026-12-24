"""The Ensemble plugin (plugins/ensemble) for Claude Code and Codex: its files, its launcher, and how it
shares the work with a clone's own hooks. Real sessions run it in evals/claude_plugin and evals/codex_plugin."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import ensemble
from ensemble.integrations.agents import installer as agent_installer
from ensemble.integrations.agents import plugin as agent_plugin
from ensemble.integrations.agents.installer import CODEX_EVENTS
from ensemble.integrations.claude_code import installer, plugin
from ensemble.integrations.claude_code.installer import HOOK_SPECS, PLUGIN_NAME

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "plugins" / "ensemble"
HOOK_SH = PLUGIN / "scripts" / "hook.sh"
posix = pytest.mark.skipif(sys.platform == "win32", reason="the launcher is run with sh")


# ------------------------------------------------------------------ the plugin's files


def test_the_plugin_hooks_are_the_hooks_ensemble_up_installs():
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    expected: dict[str, list[dict[str, object]]] = {}
    for spec in HOOK_SPECS:
        group: dict[str, object] = {} if spec.matcher is None else {"matcher": spec.matcher}
        command = f'sh "${{CLAUDE_PLUGIN_ROOT}}/scripts/hook.sh" {spec.event}'
        group["hooks"] = [{"type": "command", "command": command, "timeout": spec.timeout}]
        expected.setdefault(spec.claude_event, []).append(group)
    assert hooks == expected


def test_manifests_name_the_plugin_and_its_version():
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == PLUGIN_NAME
    assert manifest["version"] == ensemble.__version__
    market = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    [entry] = market["plugins"]
    assert entry["name"] == PLUGIN_NAME
    assert (REPO / entry["source"]).resolve() == PLUGIN


def test_no_mcp_server_in_the_plugin():
    """Its tools would load in every project; the clone's .mcp.json brings them where Ensemble is set up."""
    assert not (PLUGIN / ".mcp.json").exists()
    assert "mcpServers" not in json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))


def test_every_skill_has_a_name_and_a_description():
    skills = sorted(p for p in (PLUGIN / "skills").iterdir() if p.is_dir())
    assert [p.name for p in skills] == ["demo", "land", "setup", "status"]
    for folder in skills:
        text = (folder / "SKILL.md").read_text(encoding="utf-8")
        front = re.match(r"---\n(.*?)\n---\n", text, re.S)
        assert front, folder
        fields = dict(line.split(": ", 1) for line in front.group(1).splitlines())
        assert fields["name"] == folder.name
        assert 40 < len(fields["description"]) < 1024


def test_skills_only_name_commands_that_exist():
    from ensemble.cli import app

    commands = set(app.build_parser()._subparsers._group_actions[0].choices)  # type: ignore[union-attr]
    for skill in (PLUGIN / "skills").glob("*/SKILL.md"):
        for used in re.findall(r"`ensemble ([a-z][a-z-]*)", skill.read_text(encoding="utf-8")):
            assert used in commands, (skill.parent.name, used)


# ------------------------------------------------------------------ the launcher (scripts/hook.sh)


def _fake_ensemble(folder: Path) -> Path:
    """An `ensemble` (or a python) that logs its arguments to calls.log and its stdin to calls.log.in."""
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "calls.log"
    script = folder / "ensemble"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{log}"\n'
        f'cat > "{log}.in"\n'
        'echo \'{"hookSpecificOutput": {"hookEventName": "X"}}\'\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return log


def _run(event: str, project: Path, path: str, stdin: str = '{"session_id": "s"}') -> subprocess.CompletedProcess[str]:
    env = {"PATH": path, "CLAUDE_PROJECT_DIR": str(project), "HOME": str(project)}
    return subprocess.run(
        [SH, str(HOOK_SH), event], input=stdin, capture_output=True, text=True, env=env, cwd=project, check=False
    )


def _calls(log: Path) -> list[dict[str, str]]:
    if not log.exists():
        return []
    stdin = Path(f"{log}.in").read_text(encoding="utf-8")
    return [{"argv": line, "stdin": stdin} for line in log.read_text(encoding="utf-8").splitlines()]


def _repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


SH = shutil.which("sh") or "/bin/sh"
SYSTEM_PATH = os.pathsep.join(p for p in ("/usr/bin", "/bin") if os.path.isdir(p))


@posix
def test_the_launcher_is_valid_posix_sh():
    subprocess.run(["sh", "-n", str(HOOK_SH)], check=True)


@posix
@pytest.mark.parametrize("event", [s.event for s in HOOK_SPECS])
def test_outside_ensemble_it_exits_at_once_without_starting_ensemble(tmp_path, event):
    log = _fake_ensemble(tmp_path / "bin")
    plain = tmp_path / "plain"
    plain.mkdir()
    for project in (plain, _repo(tmp_path / "repo")):
        done = _run(event, project, f"{tmp_path / 'bin'}{os.pathsep}{SYSTEM_PATH}")
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    assert _calls(log) == []


@posix
def test_a_team_repo_not_joined_tells_the_person_once(tmp_path):
    repo = _repo(tmp_path / "repo")
    (repo / ".ensemble").mkdir()
    (repo / ".ensemble" / "team.json").write_text("{}")
    start = _run("session-start", repo, SYSTEM_PATH)
    assert start.returncode == 0
    assert "/ensemble:setup" in json.loads(start.stdout)["systemMessage"]
    assert _run("pre-tool-use", repo, SYSTEM_PATH).stdout == ""


@posix
def test_a_set_up_repo_runs_ensemble_with_the_payload(tmp_path):
    log = _fake_ensemble(tmp_path / "bin")
    repo = _repo(tmp_path / "repo")
    (repo / ".ensemble").mkdir()
    (repo / ".ensemble" / "config.json").write_text("{}")
    sub = repo / "src" / "deep"
    sub.mkdir(parents=True)  # Claude Code started in a subfolder: the root is still found
    done = _run("pre-tool-use", sub, f"{tmp_path / 'bin'}{os.pathsep}{SYSTEM_PATH}", stdin='{"tool_name": "Edit"}')
    assert done.returncode == 0
    assert json.loads(done.stdout) == {"hookSpecificOutput": {"hookEventName": "X"}}
    [call] = _calls(log)
    assert call["argv"] == "hook pre-tool-use --plugin"
    assert call["stdin"] == '{"tool_name": "Edit"}'


@posix
def test_the_clones_recorded_install_comes_before_path(tmp_path):
    recorded = _fake_ensemble(tmp_path / "venv")
    python = tmp_path / "venv" / "python"
    (tmp_path / "venv" / "ensemble").rename(python)
    on_path = _fake_ensemble(tmp_path / "bin")
    repo = _repo(tmp_path / "repo")
    (repo / ".ensemble").mkdir()
    (repo / ".ensemble" / "config.json").write_text("{}")
    subprocess.run(["git", "-C", str(repo), "config", "ensemble.python", str(python)], check=True)
    _run("stop", repo, f"{tmp_path / 'bin'}{os.pathsep}{SYSTEM_PATH}")
    assert [c["argv"] for c in _calls(recorded)] == ["-m ensemble hook stop --plugin"]
    assert _calls(on_path) == []


@posix
def test_set_up_but_not_installed_says_so_at_session_start(tmp_path):
    repo = _repo(tmp_path / "repo")
    (repo / ".ensemble").mkdir()
    (repo / ".ensemble" / "config.json").write_text("{}")
    start = _run("session-start", repo, SYSTEM_PATH)
    assert "not installed on this machine" in json.loads(start.stdout)["systemMessage"]
    assert _run("post-tool-use", repo, SYSTEM_PATH).stdout == ""


@posix
def test_the_launcher_needs_no_git(tmp_path):
    """No git on PATH (a fresh machine): still quiet, never an error."""
    if shutil.which("dirname", path=SYSTEM_PATH) is None:
        pytest.skip("no dirname")
    bare = tmp_path / "bin"
    bare.mkdir()
    for tool in ("dirname", "cat", "printf"):
        found = shutil.which(tool, path=SYSTEM_PATH)
        if found:
            (bare / tool).symlink_to(found)
    project = tmp_path / "p"
    (project / ".ensemble").mkdir(parents=True)
    (project / ".ensemble" / "config.json").write_text("{}")
    done = _run("session-start", project, str(bare))
    assert done.returncode == 0
    assert "not installed" in done.stdout


# ------------------------------------------------------------------ ensemble hook --plugin


@pytest.fixture
def clone(tmp_path, monkeypatch):
    repo = _repo(tmp_path / "repo")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for var in ("ENSEMBLE_SERVER", "ENSEMBLE_PROJECT", "ENSEMBLE_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    return repo


def _plugin_hook(event, monkeypatch):
    ran: list[str] = []
    monkeypatch.setattr(plugin.entry, "main", lambda e, stdin=None, stdout=None: ran.append(e) or 0)
    out = io.StringIO()
    assert plugin.main(event, io.StringIO("{}"), out) == 0
    return out.getvalue(), ran


def test_the_plugin_steps_aside_for_the_clones_own_hooks(clone, monkeypatch):
    settings = clone / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps(installer.add_hooks({}, "local")))
    (clone / ".ensemble").mkdir()
    (clone / ".ensemble" / "config.json").write_text(json.dumps({"server": "http://x", "project_id": "p"}))
    assert _plugin_hook("session-start", monkeypatch) == ("", [])


def test_not_joined_yet_is_said_to_the_person_not_the_agent(clone, monkeypatch):
    (clone / ".ensemble").mkdir()
    (clone / ".ensemble" / "config.json").write_text(json.dumps({"server": "http://x", "project_id": "p"}))
    shown, ran = _plugin_hook("session-start", monkeypatch)
    assert ran == []
    assert set(json.loads(shown)) == {"systemMessage"}
    assert _plugin_hook("pre-tool-use", monkeypatch) == ("", [])


def test_a_joined_clone_runs_the_ordinary_hook(clone, monkeypatch):
    from ensemble.cli.context import store_credentials

    (clone / ".ensemble").mkdir()
    (clone / ".ensemble" / "config.json").write_text(json.dumps({"server": "http://x", "project_id": "p"}))
    store_credentials("http://x", "p", "tok", "sara")
    assert _plugin_hook("pre-tool-use", monkeypatch) == ("", ["pre-tool-use"])


# ------------------------------------------------------------------ ensemble up / install with the plugin


def _enable(path: Path, value: bool, key: str = "ensemble@ensemble") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data.setdefault("enabledPlugins", {})[key] = value
    path.write_text(json.dumps(data))


def test_plugin_enabled_follows_claude_codes_precedence(clone, tmp_path):
    user = tmp_path / "claude" / "settings.json"
    project = clone / ".claude" / "settings.json"
    local = clone / ".claude" / "settings.local.json"
    assert not installer.plugin_enabled(str(clone))
    _enable(user, True)
    assert installer.plugin_enabled(str(clone))
    _enable(local, False)  # this clone turned it off
    assert not installer.plugin_enabled(str(clone))
    _enable(local, True)
    _enable(project, False)
    assert installer.plugin_enabled(str(clone))  # local beats project
    _enable(user, True, key="ensemble-other@x")
    (user.parent / "settings.json").write_text("not json")  # a broken file is skipped, not fatal
    assert installer.plugin_enabled(str(clone))


def test_a_cloud_session_gets_hooks_of_its_own_even_with_the_plugin_enabled(clone, tmp_path, monkeypatch):
    """Measured: in a cloud session the plugin the repository enables isn't loaded."""
    _enable(clone / ".claude" / "settings.json", True)
    monkeypatch.setenv("CLAUDE_CODE_REMOTE", "true")
    assert not installer.plugin_enabled(str(clone))
    report = installer.install(str(clone), "local")
    assert not report.plugin
    assert installer.repo_hooks(str(clone))


def test_with_the_plugin_up_writes_no_hooks_only_the_mcp_server(clone, tmp_path):
    _enable(tmp_path / "claude" / "settings.json", True)
    report = installer.install(str(clone), "local")
    assert report.plugin
    assert report.hooks_installed == 0
    assert not (clone / ".claude" / "settings.local.json").exists()
    assert installer.MCP_SERVER_NAME in json.loads((clone / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    state = installer.inspect(str(clone))
    assert state.hooked
    assert state.plugin
    assert not state.hook_events


def test_a_team_still_commits_its_hooks_with_the_plugin(clone, tmp_path):
    """Teammates without the plugin need them; the plugin steps aside where they are."""
    _enable(tmp_path / "claude" / "settings.json", True)
    report = installer.install(str(clone), "project")
    assert not report.plugin
    assert installer.installed_events(installer.read_json_object(str(clone / ".claude" / "settings.json")))


def test_clone_hooks_written_before_the_plugin_are_kept(clone, tmp_path):
    installer.install(str(clone), "local")
    _enable(tmp_path / "claude" / "settings.json", True)
    report = installer.install(str(clone), "local")  # a re-run of up: nothing to remove or double
    assert not report.plugin
    assert installer.repo_hooks(str(clone))


# ------------------------------------------------------------------ the Codex plugin (.codex-plugin)


def test_the_codex_plugin_hooks_are_the_hooks_ensemble_up_installs_for_codex():
    manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
    hooks = json.loads((PLUGIN / manifest["hooks"]).read_text(encoding="utf-8"))["hooks"]
    expected: dict[str, list[dict[str, object]]] = {}
    for event in CODEX_EVENTS:
        group: dict[str, object] = {} if event.matcher is None else {"matcher": event.matcher}
        command = f'sh "${{PLUGIN_ROOT}}/scripts/hook.sh" codex {event.native}'
        group["hooks"] = [{"type": "command", "command": command, "timeout": event.timeout}]
        expected.setdefault(event.native, []).append(group)
    assert hooks == expected


def test_the_codex_manifest_and_marketplace():
    manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
    claude = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert (manifest["name"], manifest["version"]) == (claude["name"], ensemble.__version__)
    assert (PLUGIN / manifest["skills"]).is_dir()
    assert "mcpServers" not in manifest
    market = json.loads((REPO / ".agents" / "plugins" / "marketplace.json").read_text(encoding="utf-8"))
    [entry] = market["plugins"]
    assert entry["name"] == manifest["name"]
    assert (REPO / entry["source"]["path"]).resolve() == PLUGIN


@posix
def test_the_launcher_runs_the_codex_hook_with_the_payload(tmp_path):
    log = _fake_ensemble(tmp_path / "bin")
    repo = _repo(tmp_path / "repo")
    (repo / ".ensemble").mkdir()
    (repo / ".ensemble" / "config.json").write_text("{}")
    env = {"PATH": f"{tmp_path / 'bin'}{os.pathsep}{SYSTEM_PATH}", "HOME": str(repo)}
    done = subprocess.run(
        [SH, str(HOOK_SH), "codex", "PreToolUse"],
        input='{"tool_name": "Bash"}',
        capture_output=True,
        text=True,
        env=env,
        cwd=repo,
        check=False,
    )
    assert done.returncode == 0
    [call] = _calls(log)
    assert call["argv"] == "hook --agent codex PreToolUse --plugin"
    assert call["stdin"] == '{"tool_name": "Bash"}'


@posix
def test_the_codex_launcher_tells_the_person_at_session_start_only(tmp_path):
    repo = _repo(tmp_path / "repo")
    (repo / ".ensemble").mkdir()
    (repo / ".ensemble" / "team.json").write_text("{}")
    env = {"PATH": SYSTEM_PATH, "HOME": str(repo)}

    def run(event: str) -> str:
        args = [SH, str(HOOK_SH), "codex", event]
        return subprocess.run(args, input="{}", capture_output=True, text=True, env=env, cwd=repo, check=True).stdout

    assert "join" in json.loads(run("SessionStart"))["systemMessage"]
    assert run("PreToolUse") == ""


@pytest.fixture
def codex_clone(tmp_path, monkeypatch):
    repo = _repo(tmp_path / "repo")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for var in ("ENSEMBLE_SERVER", "ENSEMBLE_PROJECT", "ENSEMBLE_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    (repo / ".ensemble").mkdir()
    (repo / ".ensemble" / "config.json").write_text(json.dumps({"server": "http://x", "project_id": "p"}))
    return repo


def _codex_hook(native: str, monkeypatch: pytest.MonkeyPatch) -> tuple[str, list[str]]:
    ran: list[str] = []
    monkeypatch.setattr(agent_plugin.entry, "main", lambda a, e, stdin=None, stdout=None: ran.append(e) or 0)
    out = io.StringIO()
    assert agent_plugin.main("codex", native, io.StringIO("{}"), out) == 0
    return out.getvalue(), ran


def test_codex_not_joined_yet_is_said_to_the_person_not_the_agent(codex_clone, monkeypatch):
    shown, ran = _codex_hook("SessionStart", monkeypatch)
    assert ran == []
    assert set(json.loads(shown)) == {"systemMessage"}
    assert _codex_hook("PreToolUse", monkeypatch) == ("", [])


def test_a_joined_clone_runs_the_codex_hook(codex_clone, monkeypatch):
    from ensemble.cli.context import store_credentials

    store_credentials("http://x", "p", "tok", "sara")
    assert _codex_hook("PreToolUse", monkeypatch) == ("", ["PreToolUse"])


def test_the_plugin_steps_aside_for_the_clones_own_codex_hooks(codex_clone, monkeypatch):
    from ensemble.cli.context import store_credentials

    store_credentials("http://x", "p", "tok", "sara")
    agent_installer.install(str(codex_clone), "codex")
    assert _codex_hook("PreToolUse", monkeypatch) == ("", [])


def test_codex_plugin_enabled_reads_codexs_config(tmp_path):
    config = tmp_path / "config.toml"
    assert not agent_installer.codex_plugin_enabled(str(tmp_path))
    config.write_text('[plugins."ensemble@ensemble"]\nenabled = false\n')
    assert not agent_installer.codex_plugin_enabled(str(tmp_path))
    config.write_text(
        'model = "x"\n\n[plugins."other@x"]\nenabled = true\n\n[plugins."ensemble@ensemble"]\nenabled = true\n'
    )
    assert agent_installer.codex_plugin_enabled(str(tmp_path))


def test_without_hooks_install_writes_only_codexs_mcp_server(tmp_path):
    repo = _repo(tmp_path / "repo")
    agent_installer.install(str(repo), "codex", hooks=False)
    assert not (repo / ".codex" / "hooks.json").exists()
    assert agent_installer.has_codex_mcp(str(repo))
    assert agent_installer.installed(str(repo)) == []


# ------------------------------------------------------------------ the edition for Claude's plugin directory

EDITION = REPO / "plugins" / "ensemble-agents"


def test_the_directory_edition_has_the_plugins_skills_and_nothing_that_runs():
    """Claude's plugin directory takes hooks and scripts only from Verified organizations (validation,
    2026-12-23): its edition is the skills alone, made from the plugin's by scripts/directory_plugin.py."""
    check = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "directory_plugin.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0, check.stdout
    files = sorted(p.relative_to(EDITION).as_posix() for p in EDITION.rglob("*") if p.is_file())
    skills = sorted(f"skills/{p.parent.name}/SKILL.md" for p in (PLUGIN / "skills").glob("*/SKILL.md"))
    assert files == sorted([".claude-plugin/icon.png", ".claude-plugin/plugin.json", "README.md", *skills])
    manifest = json.loads((EDITION / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert (manifest["name"], manifest["version"]) == ("ensemble-agents", ensemble.__version__)
    assert manifest["name"] != PLUGIN_NAME  # so `ensemble up` writes the hooks for its users
    for path in EDITION.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        assert "/ensemble:" not in text, path  # its skills are /ensemble-agents:…
        assert "git+https" not in text, path  # nothing that changes where code comes from
        assert "| sh" not in text, path
        # nor any MCP server it doesn't declare (2026-12-24): its setup runs `ensemble up --no-mcp`
        assert "mcp" not in text.replace("--no-mcp", "").lower(), path
        assert ".codex/config.toml" not in text, path
    setup = (EDITION / "skills" / "setup" / "SKILL.md").read_text(encoding="utf-8")
    runs = re.findall(r"`ensemble up [^`]*`", setup)  # with options: what it runs ("`ensemble up` wrote" is not)
    assert len(runs) >= 5, runs
    assert all("--no-mcp" in run for run in runs), runs
    assert not re.search(r"(?i)run `ensemble up`|: `ensemble up`", setup)
