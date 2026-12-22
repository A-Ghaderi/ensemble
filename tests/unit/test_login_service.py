"""The login service `ensemble up --service` installs: what it runs, and how it is loaded and removed."""

from __future__ import annotations

import plistlib
import sys

import pytest

from ensemble.cli import service
from ensemble.cli.commands import server

POSIX_PATHS = pytest.mark.skipif(sys.platform == "win32", reason="launchd and systemd files hold POSIX paths")


@POSIX_PATHS
def test_launchd_definition_runs_the_server_and_never_holds_the_token(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    s = service.spec("launchd", "/py/bin/python3", 8799, "/data/ensemble", {"ENSEMBLE_SEMANTIC": "off"})
    plist = plistlib.loads(s.content)
    assert s.path == str(tmp_path / "Library" / "LaunchAgents" / "dev.ensemble.server.plist")
    argv = plist["ProgramArguments"]
    assert argv[:4] == ["/py/bin/python3", "-m", "ensemble", "serve"]
    assert argv[argv.index("--admin-token-file") + 1] == "/data/ensemble/admin_token"
    assert argv[argv.index("--port") + 1] == "8799"
    assert plist["KeepAlive"] is True
    assert plist["RunAtLoad"] is True
    assert plist["EnvironmentVariables"] == {"ENSEMBLE_SEMANTIC": "off"}
    assert b"adm_" not in s.content


@POSIX_PATHS
def test_systemd_definition(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    s = service.spec("systemd", "/py/bin/python3", 8799, "/data/ens", {"PATH": "/a b:/usr/bin"})
    text = s.content.decode()
    assert s.path == str(tmp_path / "cfg" / "systemd" / "user" / "ensemble-server.service")
    assert "ExecStart=/py/bin/python3 -m ensemble serve --port 8799" in text
    assert "--admin-token-file /data/ens/admin_token" in text
    assert "Environment='PATH=/a b:/usr/bin'" in text
    assert "Restart=always" in text


@pytest.mark.parametrize("platform", ["launchd", "systemd"])
def test_install_and_uninstall_load_and_unload(platform, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    calls = []

    def run(cmd):
        calls.append(cmd[:3])
        return 0

    s = service.spec(platform, "/py", 1, "/d", {})
    service.install(s, run)
    assert service.installed(platform) == s.path
    loaded = calls[-1]
    assert loaded[:2] == (["launchctl", "bootstrap"] if platform == "launchd" else ["systemctl", "--user"])
    calls.clear()
    assert service.uninstall(platform, run)
    assert service.installed(platform) is None
    assert calls[0][:2] == (["launchctl", "bootout"] if platform == "launchd" else ["systemctl", "--user"])
    assert not service.uninstall(platform, run)  # nothing left to remove


def test_a_failed_load_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(service.time, "sleep", lambda s: None)
    with pytest.raises(OSError, match="could not load"):
        service.install(service.spec("launchd", "/py", 1, "/d", {}), lambda cmd: 1)


def test_admin_token_file(tmp_path):
    f = tmp_path / "admin_token"
    f.write_text("adm_secret\n")
    assert server._read_token_file(str(f)) == "adm_secret"
    assert server._read_token_file(None) == ""
    f.write_text("\n")
    with pytest.raises(server.CliError, match="empty"):
        server._read_token_file(str(f))
    with pytest.raises(server.CliError, match="cannot read"):
        server._read_token_file(str(tmp_path / "missing"))


def test_load_is_retried_while_the_old_definition_unloads(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(service.time, "sleep", lambda s: None)
    answers = iter([0, 5, 5, 0])  # bootout, then bootstrap fails twice ("already loaded"), then works
    service.install(service.spec("launchd", "/py", 1, "/d", {}), lambda cmd: next(answers))
