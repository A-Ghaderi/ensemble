"""The committed session-start hook in a Claude Code cloud session: it installs Ensemble with uv when it's
missing and runs `ensemble up`, then the hook itself (measured in real cloud sessions, docs/EVALS.md)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from ensemble.integrations.claude_code import installer

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the hooks run with sh")
SYSTEM_PATH = os.pathsep.join(p for p in ("/usr/bin", "/bin") if os.path.isdir(p))


def _script(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _setup(tmp_path: Path, *, with_uv: bool) -> tuple[Path, Path, Path]:
    bin_dir, log, repo = tmp_path / "bin", tmp_path / "calls.log", tmp_path / "repo"
    bin_dir.mkdir()
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    fake = f'echo "ensemble $*" >> "{log}"\n[ "$1" = hook ] && cat >> "{log}"\nexit 0\n'
    git = shutil.which("git", path=SYSTEM_PATH) or shutil.which("git")
    _script(bin_dir / "git", f'[ "$1" = ls-remote ] || exec "{git}" "$@"\n'
            "printf 'a\\trefs/tags/%s\\n' v0.11.0rc1 v0.10.0 v0.9.0\n")  # fmt: skip
    if with_uv:  # `uv tool install` puts `ensemble` on PATH, as in the cloud image
        _script(bin_dir / "uv", f'echo "uv $*" >> "{log}"\ncat > "{bin_dir}/ensemble" <<\'EOF\'\n#!/bin/sh\n{fake}EOF\n'
                f'chmod +x "{bin_dir}/ensemble"\n')  # fmt: skip
    return bin_dir, log, repo


def _run(command: str, bin_dir: Path, repo: Path, cloud: bool) -> subprocess.CompletedProcess[str]:
    env = {"PATH": f"{bin_dir}{os.pathsep}{SYSTEM_PATH}", "HOME": str(repo), "CLAUDE_PROJECT_DIR": str(repo)}
    if cloud:
        env["CLAUDE_CODE_REMOTE"] = "true"
    sh = shutil.which("sh") or "/bin/sh"
    return subprocess.run(
        [sh, "-c", command], input='{"session_id": "s"}', capture_output=True, text=True, env=env, cwd=repo, check=False
    )


def test_in_a_cloud_session_it_installs_joins_then_runs_the_hook(tmp_path):
    bin_dir, log, repo = _setup(tmp_path, with_uv=True)
    done = _run(installer.hook_command("session-start", "project"), bin_dir, repo, cloud=True)
    assert done.returncode == 0, done.stderr
    lines = log.read_text().splitlines()
    assert lines[0] == f"uv tool install -q {installer.INSTALL_SPEC}@v0.10.0"
    assert lines[1] == "ensemble up --agents none"
    assert lines[2:] == ["ensemble hook session-start", '{"session_id": "s"}']  # the payload reaches the hook


def test_in_a_cloud_session_already_installed_it_only_runs_up_and_the_hook(tmp_path):
    bin_dir, log, repo = _setup(tmp_path, with_uv=True)
    _run(installer.hook_command("session-start", "project"), bin_dir, repo, cloud=True)
    log.write_text("")
    _run(installer.hook_command("session-start", "project"), bin_dir, repo, cloud=True)  # a resumed session
    assert log.read_text().splitlines()[:2] == ["ensemble up --agents none", "ensemble hook session-start"]


def test_in_a_cloud_session_without_uv_every_hook_stays_quiet(tmp_path):
    bin_dir, log, repo = _setup(tmp_path, with_uv=False)
    for spec in installer.HOOK_SPECS:
        done = _run(installer.hook_command(spec.event, "project"), bin_dir, repo, cloud=True)
        assert (done.returncode, done.stdout, done.stderr) == (0, "", ""), spec.event
    assert not log.exists()


def test_outside_the_cloud_it_installs_nothing(tmp_path):
    bin_dir, log, repo = _setup(tmp_path, with_uv=True)
    done = _run(installer.hook_command("session-start", "project"), bin_dir, repo, cloud=False)
    assert done.returncode == 1
    assert "not installed" in done.stderr
    assert not log.exists()


def test_only_the_committed_session_start_hook_gets_the_longer_timeout():
    timeouts = {
        (s.event, scope): installer.hook_timeout(s, scope)
        for s in installer.HOOK_SPECS
        for scope in ("local", "project")
    }
    assert timeouts[("session-start", "project")] == installer.CLOUD_START_TIMEOUT
    assert all(t == next(s.timeout for s in installer.HOOK_SPECS if s.event == e)
               for (e, scope), t in timeouts.items() if (e, scope) != ("session-start", "project"))  # fmt: skip


def test_in_a_cloud_session_the_mcp_server_installs_ensemble_if_the_hook_has_not_yet(tmp_path):
    bin_dir, log, repo = _setup(tmp_path, with_uv=True)
    entry = installer.mcp_entry("project")
    done = _run(entry["args"][1], bin_dir, repo, cloud=True)
    assert done.returncode == 0, done.stderr
    assert log.read_text().splitlines()[:2] == [f"uv tool install -q {installer.INSTALL_SPEC}@v0.10.0", "ensemble mcp"]


def test_in_a_cloud_session_without_a_release_to_read_nothing_is_installed(tmp_path):
    bin_dir, log, repo = _setup(tmp_path, with_uv=True)
    _script(bin_dir / "git", "echo offline >&2\nexit 128\n")
    done = _run(installer.hook_command("session-start", "project"), bin_dir, repo, cloud=True)
    assert done.returncode == 0
    assert not done.stderr
    assert not log.exists()
