"""Versions working together: the server refuses clients too old for it, and `ensemble update` updates an
install the way it was installed, then replaces what still runs the old code."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from ensemble import __version__, compat
from ensemble.cli.commands import setup, update
from ensemble.client import ApiError, Client
from ensemble.daemon import control
from ensemble.daemon.runtime import Runtime
from ensemble.server.app import create_app


def test_versions_compare_by_number_not_text():
    assert compat.parse("0.10.0") > compat.parse("0.9.3")
    assert compat.parse("v1.2") == (1, 2, 0)
    assert compat.parse("0.2.1rc1+g3f") == (0, 2, 1)
    assert compat.parse("nonsense") == (0, 0, 0)
    assert compat.older("0.1.9", "0.2.0")
    assert not compat.older("0.2.0", "0.2.0")


def test_only_ensemble_clients_are_versioned():
    assert compat.client_version("ensemble-client/0.3.1") == "0.3.1"
    assert compat.client_version("ensemble-daemon/0.3.1 extra") == "0.3.1"
    assert compat.client_version("Mozilla/5.0") is None


@pytest.fixture
def api(tmp_path):
    with TestClient(create_app(db_path=str(tmp_path / "v.db"), admin_token="adm")) as client:
        yield client


def test_the_server_refuses_a_client_too_old_for_it_and_says_how_to_update(api, monkeypatch):
    monkeypatch.setattr(compat, "MIN_CLIENT", "9.0.0")
    old = {"User-Agent": "ensemble-client/0.1.0", "Authorization": "Bearer adm"}
    r = api.post("/api/v1/admin/projects", json={"name": "x"}, headers=old)
    assert r.status_code == 426
    assert "ensemble update" in r.json()["detail"]
    assert r.json()["min_client"] == "9.0.0"
    # health always answers, so an old client can still find out what to do
    health = api.get("/api/v1/health", headers=old)
    assert health.status_code == 200
    assert health.json()["min_client"] == "9.0.0"
    # browsers (the dashboard) aren't Ensemble clients
    assert api.get("/api/v1/health", headers={"User-Agent": "Mozilla/5.0"}).status_code == 200


def test_every_answer_names_the_server_version(api):
    r = api.get("/api/v1/health")
    assert r.headers["x-ensemble-version"] == __version__
    assert r.json()["build"].startswith(__version__ + "+")


def test_the_client_reports_the_refusal_as_an_error(api, monkeypatch):
    monkeypatch.setattr(compat, "MIN_CLIENT", "9.0.0")
    client = Client("http://testserver")
    monkeypatch.setattr(client, "request", lambda *a, **k: _through(api, *a, **k))
    with pytest.raises(ApiError) as caught:
        client.create_project("adm", "x")
    assert caught.value.status == 426
    assert "too old" in caught.value.detail


def _through(api, method, path, body=None, params=None, token=None, timeout=None):
    headers = {"User-Agent": f"ensemble-client/{__version__}", "Authorization": f"Bearer {token or ''}"}
    r = api.request(method, path, json=body, params=params, headers=headers)
    if r.status_code >= 400:
        raise ApiError(r.status_code, r.json().get("detail", ""))
    return r.json()


def test_doctor_says_which_side_to_update():
    seen: list[tuple[bool, str, str]] = []

    def check(ok, label, fix):
        seen.append((ok, label, fix))

    setup.check_versions(check, {"version": __version__, "min_client": "0.0.1"}, local=True)
    setup.check_versions(check, {"version": __version__, "min_client": "99.0.0"}, local=True)
    setup.check_versions(check, {"version": "0.0.1"}, local=False)
    assert seen[0][0] is True
    assert seen[1][0] is False
    assert seen[1][2] == "ensemble update"
    assert seen[2][0] is False
    assert "team server" in seen[2][2]


def test_a_daemon_left_over_from_before_an_update_is_replaced(tmp_path, monkeypatch):
    rt = Runtime.for_root(str(tmp_path))
    replies = [{"ok": True, "build": "0.0.1+1"}]
    calls: list[str] = []
    monkeypatch.setattr(control, "running", lambda _rt: replies.pop(0) if replies else None)
    monkeypatch.setattr(control, "stop", lambda _rt, wait=0: calls.append("stop") or True)
    monkeypatch.setattr(control, "spawn", lambda _rt: calls.append("spawn") or True)
    control.ensure(rt)
    assert calls == ["stop", "spawn"]


def test_a_current_daemon_is_left_alone(tmp_path, monkeypatch):
    rt = Runtime.for_root(str(tmp_path))
    calls: list[str] = []
    monkeypatch.setattr(control, "running", lambda _rt: {"ok": True, "build": compat.build()})
    monkeypatch.setattr(control, "stop", lambda _rt, wait=0: calls.append("stop") or True)
    monkeypatch.setattr(control, "spawn", lambda _rt: calls.append("spawn") or True)
    control.ensure(rt)
    assert calls == []


# --------------------------------------------------------------------------- ensemble update

GIT = {"url": "https://github.com/A-Ghaderi/ensemble", "vcs_info": {"vcs": "git", "commit_id": "abc"}}


def test_update_uses_the_tool_that_installed_ensemble(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "origin", lambda: GIT)
    monkeypatch.setattr(update, "installed_extras", lambda: ["mcp", "server"])
    uv = tmp_path / "uv"
    uv.mkdir()
    (uv / "uv-receipt.toml").write_text("")
    plan = update.plan(prefix=str(uv), base_prefix="/usr")
    assert plan.method == "uv"
    assert plan.commands[0][1:] == (
        "tool",
        "upgrade",
        "ensemble-agents",
        "--reinstall-package",
        "ensemble-agents",
    )
    pipx = tmp_path / "pipx"
    pipx.mkdir()
    (pipx / "pipx_metadata.json").write_text("{}")
    assert update.plan(prefix=str(pipx), base_prefix="/usr").commands[0][1:] == ("reinstall", "ensemble-agents")


def test_update_reinstalls_from_the_same_place_into_a_virtualenv(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "origin", lambda: GIT)
    monkeypatch.setattr(update, "installed_extras", lambda: ["mcp", "server"])
    plan = update.plan(prefix=str(tmp_path), base_prefix="/usr", python="/venv/bin/python")
    assert plan.method == "pip"
    first, second = plan.commands
    spec = "ensemble-agents[mcp,server] @ git+https://github.com/A-Ghaderi/ensemble"
    assert first[0] == "/venv/bin/python"
    assert "--force-reinstall" in first
    assert first[-1] == spec
    assert second[-1] == spec  # then any new dependencies


def test_update_never_touches_a_system_python_or_a_checkout(monkeypatch, capsys):
    monkeypatch.setattr(update, "origin", dict)
    monkeypatch.setattr(update, "installed_extras", list)
    system = update.plan(prefix="/usr", base_prefix="/usr")
    assert system.method == "system"
    assert system.commands[0][-1] == "ensemble-agents"
    monkeypatch.setattr(update, "origin", lambda: {"url": "file:///src/ensemble", "dir_info": {"editable": True}})
    editable = update.plan()
    assert editable.method == "editable"
    assert "git pull" in editable.note
    assert not editable.commands


def test_update_dry_run_changes_nothing(monkeypatch, capsys):
    monkeypatch.setattr(update, "origin", lambda: GIT)
    monkeypatch.setattr(update, "installed_extras", list)
    ran: list[object] = []
    monkeypatch.setattr(update.subprocess, "run", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(update, "plan", lambda: update.Plan("pip", (("python", "-m", "pip", "install", "x"),)))
    assert update.update(type("A", (), {"dry_run": True})()) == 0
    assert not ran
    assert "pip install x" in capsys.readouterr().out


def test_installed_extras_are_read_from_what_is_installed():
    extras = update.installed_extras()
    assert "dev" not in extras
    assert "all" not in extras
    assert "server" in extras  # the test environment has the server installed
    assert json.dumps(extras)
