"""`ensemble deploy`: configuration for a team server that parses, holds no placeholders, keeps secrets private."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
import yaml

from ensemble.cli import app as cli


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_compose_is_ready_to_run(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["deploy", "compose", "--domain", "ens.example.com"]) == 0
    d = tmp_path / "ensemble-server"
    compose = yaml.safe_load((d / "docker-compose.yml").read_text())
    assert compose["services"]["ensemble"]["image"].startswith("ghcr.io/a-ghaderi/ensemble:")
    assert compose["services"]["caddy"]["ports"][:2] == ["80:80", "443:443"]
    caddy = (d / "Caddyfile").read_text()
    assert caddy.startswith("ens.example.com {")
    assert "reverse_proxy ensemble:8787" in caddy
    token = (d / "admin_token").read_text().strip()
    assert token.startswith("adm_")
    assert f"ENSEMBLE_ADMIN_TOKEN={token}" in (d / ".env").read_text()
    assert _mode(d / ".env") == 0o600
    assert _mode(d / "admin_token") == 0o600
    for f in d.iterdir():
        assert "{{" not in f.read_text(), f
    output = capsys.readouterr().out
    assert "docker compose up -d" in output
    assert "up --server https://ens.example.com" in output
    assert token not in output  # the secret stays in its file


def test_fly_and_render(tmp_path, monkeypatch):
    tomllib = pytest.importorskip("tomllib")  # Python 3.11+
    monkeypatch.chdir(tmp_path)
    assert cli.main(["deploy", "fly", "--dir", "f", "--name", "acme-ens", "--region", "fra"]) == 0
    fly = tomllib.loads((tmp_path / "f" / "fly.toml").read_text())
    assert fly["app"] == "acme-ens"
    assert fly["primary_region"] == "fra"
    assert fly["http_service"]["internal_port"] == 8787
    assert fly["http_service"]["auto_stop_machines"] == "off"  # agents hold live connections
    assert fly["mounts"][0]["destination"] == "/data"
    assert cli.main(["deploy", "render", "--dir", "r", "--image", "registry.example/ens:dev"]) == 0
    render = yaml.safe_load((tmp_path / "r" / "render.yaml").read_text())["services"][0]
    assert render["image"]["url"] == "registry.example/ens:dev"
    assert render["disk"]["mountPath"] == "/data"
    assert {"key": "ENSEMBLE_ADMIN_TOKEN", "generateValue": True} in render["envVars"]


def test_deploy_refuses_to_overwrite_and_checks_input(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["deploy", "compose"]) == 2
    assert "needs --domain" in capsys.readouterr().err
    assert cli.main(["deploy", "compose", "--domain", "a b"]) == 2
    assert cli.main(["deploy", "fly", "--name", "Bad_Name"]) == 2
    assert cli.main(["deploy", "fly"]) == 0
    first = (tmp_path / "ensemble-server" / "admin_token").read_text()
    assert cli.main(["deploy", "fly"]) == 2
    assert "exists" in capsys.readouterr().err
    assert (tmp_path / "ensemble-server" / "admin_token").read_text() == first  # untouched
    assert cli.main(["deploy", "fly", "--force"]) == 0


def test_every_placeholder_needs_a_value():
    from ensemble.cli.commands.deploy import render_template

    assert render_template("{{a}}-{{b}}", {"a": "1", "b": "2"}) == "1-2"
    with pytest.raises(KeyError):
        render_template("{{missing}}", {})


def test_the_deploy_button_blueprint_matches_the_image():
    """render.yaml at the root backs the README's "Deploy to Render" button."""
    root = Path(__file__).resolve().parents[2]
    (service,) = yaml.safe_load((root / "render.yaml").read_text())["services"]
    dockerfile = (root / "Dockerfile").read_text()
    assert service["runtime"] == "docker"
    assert (root / service["dockerfilePath"]).exists()
    env = {e["key"]: e for e in service["envVars"]}
    assert env["ENSEMBLE_DB"]["value"].startswith(service["disk"]["mountPath"] + "/")
    assert env["ENSEMBLE_ADMIN_TOKEN"] == {"key": "ENSEMBLE_ADMIN_TOKEN", "generateValue": True}
    assert f'--port", "{env["PORT"]["value"]}"' in dockerfile
    assert service["healthCheckPath"] in dockerfile
