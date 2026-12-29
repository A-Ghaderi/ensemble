"""install.sh, the one-line install: which tool it uses and what it asks it to install (with stub tools)."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="install.sh is POSIX sh; Windows installs with pip")

SCRIPT = Path(__file__).resolve().parents[2] / "install.sh"
SYSTEM = ("sh", "printf", "mkdir", "ln", "grep", "head")
# what `git ls-remote --sort=-v:refname` prints: a pre-release first, then the releases, newest first
GIT = "printf 'a\\trefs/tags/%s\\n' v0.11.0rc1 v0.10.0 v0.9.0"


def stub(folder: Path, name: str, body: str) -> None:
    path = folder / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def run(
    tmp_path: Path, tools: dict[str, str], system: tuple[str, ...] = SYSTEM, git: str | None = GIT, **env: str
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in {**tools, **({"git": git} if git else {})}.items():
        stub(bin_dir, name, body)
    for name in system:  # what the script needs from the system
        real = next((Path(d) / name for d in ("/usr/bin", "/bin") if (Path(d) / name).exists()), None)
        if real and not (bin_dir / name).exists():
            (bin_dir / name).symlink_to(real)
    return subprocess.run(
        ["/bin/sh", str(SCRIPT)],
        env={"HOME": str(tmp_path), "PATH": str(bin_dir), **env},
        capture_output=True,
        text=True,
        check=False,
    )


def test_uv_is_used_first_with_the_latest_release(tmp_path):
    record = tmp_path / "uv-args"
    result = run(tmp_path, {"uv": f'printf "%s\\n" "$@" > {record}', "pipx": "exit 9"})
    assert result.returncode == 0, result.stderr
    assert record.read_text().splitlines() == [
        "tool", "install", "--force", "--quiet",
        "ensemble-agents[server,mcp] @ git+https://github.com/A-Ghaderi/ensemble@v0.10.0",
    ]  # fmt: skip
    assert "uv tool update-shell" in result.stdout  # the stub put nothing on PATH


@pytest.mark.parametrize("git", ["echo offline >&2; exit 128", "exit 0"])
def test_without_a_release_to_read_it_installs_nothing(tmp_path, git):
    record = tmp_path / "uv-args"
    result = run(tmp_path, {"uv": f'printf "%s\\n" "$@" > {record}'}, git=git)
    assert result.returncode == 1
    assert "could not read the latest release" in result.stderr
    assert not record.exists()  # and never falls back to the main branch


def test_another_source_is_used_as_given(tmp_path):
    record = tmp_path / "uv-args"
    source = "git+https://github.com/A-Ghaderi/ensemble@dev"
    result = run(tmp_path, {"uv": f'printf "%s\\n" "$@" > {record}'}, git="exit 1", ENSEMBLE_SOURCE=source)
    assert result.returncode == 0, result.stderr
    assert record.read_text().splitlines()[-1] == f"ensemble-agents[server,mcp] @ {source}"


def test_pypi_source_extras_and_pipx(tmp_path):
    record = tmp_path / "pipx-args"
    tools = {"pipx": f'printf "%s\\n" "$@" > {record}', "ensemble": "echo ensemble 9.9"}
    result = run(tmp_path, tools, ENSEMBLE_SOURCE="pypi", ENSEMBLE_EXTRAS="server,mcp,semantic")
    assert result.returncode == 0, result.stderr
    assert record.read_text().splitlines()[-1] == "ensemble-agents[server,mcp,semantic]"
    assert "Installed: ensemble 9.9" in result.stdout
    assert "ensemble up" in result.stdout


def test_an_install_pipx_refuses_to_change_is_replaced(tmp_path):
    record = tmp_path / "pipx-args"
    result = run(tmp_path, {"pipx": f'echo "$1 $2" >> {record}\n[ "$2" != --force ]'})
    assert result.returncode == 0, result.stderr
    calls = record.read_text().splitlines()
    assert calls[:2] == ["install --force", "uninstall ensemble-agents"]
    assert calls[2].startswith("install ensemble-agents[server,mcp]")
    assert run(tmp_path, {"pipx": "exit 1"}).returncode == 1


def test_without_git_or_python_it_says_what_is_missing(tmp_path):
    no_python = run(tmp_path, {})
    assert no_python.returncode == 1
    assert "Python 3.10 or newer, or uv" in no_python.stderr
    os.remove(tmp_path / "bin" / "git")
    assert "git is required" in run(tmp_path, {}, system=("sh", "printf"), git=None).stderr


def test_the_script_is_valid_posix_sh():
    assert subprocess.run(["/bin/sh", "-n", str(SCRIPT)], check=False).returncode == 0
