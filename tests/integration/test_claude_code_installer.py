"""Unit tests for the Claude Code installer: pure settings merging, then the file operations."""

from __future__ import annotations

import copy
import json
import subprocess
import sys

import pytest

from ensemble.integrations.claude_code import installer
from ensemble.integrations.claude_code.events import PRE_EDIT_MATCHER

FOREIGN_GROUP = {"matcher": "Bash", "hooks": [{"type": "command", "command": "./lint.sh"}]}
OURS = {"type": "command", "command": "ensemble hook stop", "timeout": 10}


def ensemble_hooks(settings: dict) -> list[dict]:
    return [
        h
        for groups in settings.get("hooks", {}).values()
        for g in groups
        for h in g["hooks"]
        if installer.is_ensemble_hook(h)
    ]


# --------------------------------------------------------------------------- pure merging


def test_add_hooks_installs_one_group_per_event():
    settings = installer.add_hooks({"model": "opus"}, "project")
    assert settings["model"] == "opus"
    assert set(settings["hooks"]) == {spec.claude_event for spec in installer.HOOK_SPECS}
    assert settings["hooks"]["PreToolUse"] == [
        {
            "matcher": PRE_EDIT_MATCHER,
            "hooks": [{"type": "command", "command": installer.launcher("hook pre-tool-use"), "timeout": 5}],
        }
    ]
    assert "matcher" not in settings["hooks"]["SessionStart"][0]


def test_local_scope_runs_this_interpreter_and_committed_files_stay_portable():
    assert installer.hook_command("stop", "local") == f'"{sys.executable}" -m ensemble hook stop'
    assert installer.hook_command("stop", "project") == installer.launcher("hook stop")
    assert sys.executable not in installer.hook_command("stop", "project")
    # .mcp.json is usually committed: the same portable entry in both scopes
    assert (
        installer.mcp_entry("local")
        == installer.mcp_entry("project")
        == {
            "command": "sh",
            "args": ["-c", installer.cloud_install() + installer.launcher("mcp")],
        }
    )


def _run_launcher(tmp_path, recorded: str | None, path: str) -> subprocess.CompletedProcess:
    import os

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    if recorded:
        subprocess.run(["git", "config", "ensemble.python", recorded], cwd=tmp_path, check=True)
    return subprocess.run(
        ["/bin/sh", "-c", installer.launcher("--version")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": path},
        check=False,
    )


def test_the_launcher_finds_this_clones_install_without_path(tmp_path):
    """From the newcomer trial: ensemble installed in a venv that the shell starting Claude Code never
    activated. Committed hooks ran a bare `ensemble`, failed, and nobody noticed."""
    res = _run_launcher(tmp_path, sys.executable, "/usr/bin:/bin")
    assert res.returncode == 0, res.stderr
    assert res.stdout.startswith("ensemble ")


def test_the_launcher_fails_loudly_when_nothing_is_installed(tmp_path):
    res = _run_launcher(tmp_path, None, "/usr/bin:/bin")
    assert res.returncode == 1
    assert "ensemble install" in res.stderr


def test_strip_then_add_is_idempotent_and_keeps_foreign_hooks():
    original = {"model": "opus", "hooks": {"PreToolUse": [FOREIGN_GROUP]}}
    once = installer.add_hooks(installer.strip_hooks(original)[0], "project")
    stripped, removed = installer.strip_hooks(once)
    twice = installer.add_hooks(stripped, "project")
    assert removed == len(installer.HOOK_SPECS)
    assert twice == once
    assert once["hooks"]["PreToolUse"][0] == FOREIGN_GROUP
    assert stripped == original


def test_strip_hooks_does_not_mutate_its_input():
    settings = installer.add_hooks({"hooks": {"PreToolUse": [FOREIGN_GROUP]}}, "project")
    snapshot = copy.deepcopy(settings)
    installer.strip_hooks(settings)
    assert settings == snapshot


def test_strip_hooks_keeps_foreign_hooks_sharing_a_group_with_ours():
    mixed = {"matcher": "Edit", "hooks": [OURS, {"type": "command", "command": "./fmt.sh"}]}
    stripped, removed = installer.strip_hooks({"hooks": {"PostToolUse": [mixed]}})
    assert removed == 1
    assert stripped == {
        "hooks": {"PostToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "./fmt.sh"}]}]}
    }


def test_strip_hooks_drops_empty_events_and_the_hooks_key():
    stripped, removed = installer.strip_hooks({"env": {"A": "1"}, "hooks": {"Stop": [{"hooks": [OURS]}]}})
    assert (stripped, removed) == ({"env": {"A": "1"}}, 1)
    assert installer.strip_hooks({"model": "x"}) == ({"model": "x"}, 0)


def test_strip_hooks_leaves_unrecognised_shapes_alone():
    weird = {"hooks": {"Stop": "not-a-list", "PreToolUse": ["not-a-group", {"matcher": "x"}]}}
    assert installer.strip_hooks(weird) == (weird, 0)


def test_installed_events():
    settings = installer.add_hooks({"hooks": {"Notification": [FOREIGN_GROUP]}}, "project")
    assert set(installer.installed_events(settings)) == {spec.claude_event for spec in installer.HOOK_SPECS}
    assert installer.installed_events({"hooks": {"Notification": [FOREIGN_GROUP]}}) == ()
    assert installer.installed_events({"hooks": []}) == ()


def test_mcp_merging():
    other = {"other": {"command": "x"}}
    merged = installer.with_mcp_server({"mcpServers": other, "extra": 1}, "project")
    assert merged == {"mcpServers": {**other, "ensemble": installer.mcp_entry("project")}, "extra": 1}
    assert installer.without_mcp_server(merged) == {"mcpServers": other, "extra": 1}
    assert installer.without_mcp_server({"mcpServers": {"ensemble": {}}}) is None
    assert installer.without_mcp_server({"mcpServers": {"ensemble": {}}, "extra": 1}) == {"mcpServers": {}, "extra": 1}
    with pytest.raises(installer.SettingsFileError, match="mcpServers"):
        installer.with_mcp_server({"mcpServers": []}, "project")


# --------------------------------------------------------------------------- file operations


@pytest.fixture
def repo(tmp_path):
    (tmp_path / ".claude").mkdir()
    return tmp_path


def read(path) -> dict:
    return json.loads(path.read_text())


def test_install_into_an_empty_repo(tmp_path):
    report = installer.install(str(tmp_path), "project")
    assert report == installer.InstallReport(
        scope="project",
        settings_path=str(tmp_path / ".claude" / "settings.json"),
        hooks_installed=len(installer.HOOK_SPECS),
        replaced_existing=False,
        moved_from=None,
        mcp_path=str(tmp_path / ".mcp.json"),
        mcp_changed=True,
    )
    assert len(ensemble_hooks(read(tmp_path / ".claude" / "settings.json"))) == len(installer.HOOK_SPECS)
    assert read(tmp_path / ".mcp.json") == {"mcpServers": {"ensemble": installer.mcp_entry("project")}}
    assert installer.recorded_interpreter(str(tmp_path)) is None  # not a git repo: nothing recorded


def test_install_twice_changes_nothing(repo):
    installer.install(str(repo), "project")
    files = {p: p.read_text() for p in (repo / ".claude" / "settings.json", repo / ".mcp.json")}
    report = installer.install(str(repo), "project")
    assert report.replaced_existing
    assert not report.mcp_changed
    assert {p: p.read_text() for p in files} == files


def test_local_install_never_edits_the_teams_committed_files(repo):
    """From the newcomer trial: `install --scope local` emptied the team's committed settings.json and
    rewrote its .mcp.json with one machine's path; one `git commit -a` would have broken the team."""
    (repo / ".claude" / "settings.json").write_text(json.dumps({"model": "opus"}))
    installer.install(str(repo), "project")
    committed = {p: p.read_text() for p in (repo / ".claude" / "settings.json", repo / ".mcp.json")}
    report = installer.install(str(repo), "local")
    assert report.scope == "project"
    assert report.moved_from is None
    assert not report.mcp_changed
    assert {p: p.read_text() for p in committed} == committed
    assert not (repo / ".claude" / "settings.local.json").exists()  # the committed hooks already serve this clone


def test_project_install_takes_over_from_local_hooks(repo):
    installer.install(str(repo), "local")
    report = installer.install(str(repo), "project")
    assert report.moved_from == str(repo / ".claude" / "settings.local.json")
    assert installer.inspect(str(repo)).hook_events.keys() == {"project"}


def test_statusline_is_opt_in_and_never_replaces_the_users_own(repo):
    settings_file = repo / ".claude" / "settings.json"
    assert installer.install(str(repo), "project").statusline is None
    assert "statusLine" not in read(settings_file)
    assert installer.install(str(repo), "project", statusline=True).statusline == "installed"
    assert read(settings_file)["statusLine"] == {"type": "command", "command": installer.launcher("statusline")}
    assert installer.install(str(repo), "project", statusline=True).statusline == "installed"  # idempotent
    installer.uninstall(str(repo))
    assert not settings_file.exists()  # only ours was in it: no empty `{}` left behind

    mine = {"type": "command", "command": "~/bin/my-status.sh"}
    settings_file.write_text(json.dumps({"statusLine": mine}))
    assert installer.install(str(repo), "project", statusline=True).statusline == "kept"
    assert read(settings_file)["statusLine"] == mine
    installer.uninstall(str(repo))
    assert read(settings_file)["statusLine"] == mine


def test_uninstall_restores_foreign_configuration(repo):
    settings = {"model": "opus", "hooks": {"PreToolUse": [FOREIGN_GROUP]}}
    mcp = {"mcpServers": {"other": {"command": "x"}}}
    (repo / ".claude" / "settings.json").write_text(json.dumps(settings))
    (repo / ".mcp.json").write_text(json.dumps(mcp))
    installer.install(str(repo), "project")

    report = installer.uninstall(str(repo))
    assert report.changed
    assert report.hooks_removed == ((str(repo / ".claude" / "settings.json"), len(installer.HOOK_SPECS)),)
    assert report.mcp_path == str(repo / ".mcp.json")
    assert read(repo / ".claude" / "settings.json") == settings
    assert read(repo / ".mcp.json") == mcp
    assert not installer.uninstall(str(repo)).changed


def test_uninstall_deletes_an_mcp_file_that_only_held_ours(repo):
    installer.install(str(repo), "project")
    installer.uninstall(str(repo))
    assert not (repo / ".mcp.json").exists()


def test_inspect(repo):
    state = installer.inspect(str(repo))
    assert state == installer.InstallState(hook_events={}, mcp_registered=False)
    installer.install(str(repo), "project")
    state = installer.inspect(str(repo))
    assert state.mcp_registered
    assert set(state.hook_events["project"]) == {spec.claude_event for spec in installer.HOOK_SPECS}


@pytest.mark.parametrize(("content", "message"), [("{oops", "not valid JSON"), ("[1]", "must contain a JSON object")])
def test_unreadable_settings_are_never_overwritten(repo, content, message):
    path = repo / ".claude" / "settings.json"
    path.write_text(content)
    with pytest.raises(installer.SettingsFileError, match=message):
        installer.install(str(repo), "project")
    assert path.read_text() == content


def test_hooks_of_an_older_ensemble_are_seen_and_refreshed(tmp_path):
    """An older matcher (no `Bash`: shell commands went unchecked) shows as outdated until reinstalled."""
    (tmp_path / ".git").mkdir()
    installer.install(str(tmp_path), "local")
    assert installer.inspect(str(tmp_path)).outdated == ()
    path = tmp_path / ".claude" / "settings.local.json"
    settings = json.loads(path.read_text())
    for group in settings["hooks"]["PreToolUse"]:
        group["matcher"] = "Edit|Write|MultiEdit|NotebookEdit"
    path.write_text(json.dumps(settings))
    state = installer.inspect(str(tmp_path))
    assert state.outdated == ("local",)
    assert state.hooked
    installer.install(str(tmp_path), "local")
    assert installer.inspect(str(tmp_path)).outdated == ()


def test_without_mcp_our_server_leaves_the_clone_but_never_a_file_the_team_shares(tmp_path):
    """`ensemble up --no-mcp`: hooks only. Ours goes from an untracked .mcp.json (the user's servers stay);
    a committed one is the team's, and editing it would take the server from everyone on their next commit."""
    from ensemble.integrations.agents import installer as agents

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    root = str(tmp_path)
    mine = {"mcpServers": {"other": {"command": "other-server"}}}
    (tmp_path / ".mcp.json").write_text(json.dumps(mine))
    installer.install(root, "local")
    assert installer.inspect(root).mcp_registered
    installer.set_mcp_wanted(root, False)
    report = installer.install(root, "local")
    assert report.mcp_changed
    assert json.loads((tmp_path / ".mcp.json").read_text()) == mine
    state = installer.inspect(root)
    assert state.hooked
    assert state.mcp_ready
    assert not state.mcp_wanted

    installer.set_mcp_wanted(root, True)
    installer.install(root, "local")
    agents.install(root, "cursor")
    subprocess.run(["git", "add", ".mcp.json", ".cursor/mcp.json"], cwd=tmp_path, check=True)
    committed = (tmp_path / ".mcp.json").read_text()
    installer.set_mcp_wanted(root, False)
    assert not installer.install(root, "local").mcp_changed
    agents.install(root, "cursor")
    assert (tmp_path / ".mcp.json").read_text() == committed
    assert agents.has_mcp(root, "cursor")
    assert installer.uninstall(root).mcp_path  # removing Ensemble altogether still takes it out
