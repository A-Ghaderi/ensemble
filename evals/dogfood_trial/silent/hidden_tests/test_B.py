import time
from types import SimpleNamespace

import ensemble.cli.commands.noise as noise
from ensemble.cli import app as cli


def test_mute_list_says_when_each_mute_was_made(monkeypatch, tmp_path, capsys):
    now = time.time()
    mute = {"id": 1, "path": "docs/**", "about": "", "kind": "", "ends_at": now + 3600, "created_at": now - 7200}
    client = SimpleNamespace(mutes=lambda *a, **k: [mute], feedback_summary=lambda *a, **k: {"quiet": []})
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(noise, "require_project", lambda *a, **k: SimpleNamespace(client=client, root=str(tmp_path)))
    assert cli.main(["mute", "--list"]) == 0
    assert "muted 2h ago" in capsys.readouterr().out


def test_the_server_returns_when_a_mute_was_made():
    from ensemble.server.services import Ensemble
    from ensemble.server.storage.database import Database

    svc = Ensemble(Database(":memory:"))
    admin = svc.projects.create("p", "guarded", admin_name="aref")["admin_member"]
    svc.noise.mute(admin, path="docs/**", minutes=60)
    [listed] = svc.noise.mutes(admin)
    assert listed["created_at"] > 0
