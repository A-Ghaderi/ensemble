"""People's data: retention, export and forgetting a member."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ensemble.server.app import create_app
from ensemble.server.errors import InvalidInput, PermissionDenied

DAY = 86400


def busy(team):
    """sara works, talks to aref and records a decision; aref gets warned about her edit."""
    svc = team.svc
    svc.sessions.heartbeat(team.m("sara"), team.s("sara"), focus="Add VAT to invoices")
    intent = svc.intents.declare(team.m("sara"), title="Add VAT", scope=["billing/**"], session_id=team.s("sara"))
    svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/invoice.py", ["compute_tax"])
    svc.notifications.send_message(team.m("sara"), "aref", "careful with compute_tax, I'm in it")
    svc.decisions.record(team.m("sara"), "Money is stored in cents")
    svc.activity.check(team.m("aref"), "billing/invoice.py", ["compute_tax"], team.s("aref"))
    return intent["intent"]["id"]


def test_old_activity_is_deleted_and_decisions_stay(team, clock):
    intent_id = busy(team)
    team.svc.intents.update(team.m("sara"), intent_id, status="done")
    team.svc.sessions.end(team.m("sara"), team.s("sara"))
    assert team.svc.privacy.prune(team.pid) == {}  # nothing is old yet
    clock.advance(hours=24 * 91)
    gone = team.svc.privacy.prune(team.pid)
    assert {"edits", "notifications", "events", "warnings", "intents"} <= gone.keys()
    rows = team.svc.store.lifecycle.project_rows(team.pid)
    assert rows["edits"] == []
    assert rows["notifications"] == []
    assert rows["intents"] == []
    assert [d["title"] for d in rows["decisions"]] == ["Money is stored in cents"]
    assert all(s["focus"] is None for s in rows["sessions"] if s["status"] == "ended")


def test_retention_is_a_setting_and_runs_from_the_status_hourly(team, clock):
    busy(team)
    team.svc.projects.update_settings(team.m("aref"), {"retention_days": 1})
    with pytest.raises(InvalidInput):
        team.svc.projects.update_settings(team.m("aref"), {"retention_days": 0})
    clock.advance(hours=25)
    team.svc.views.status(team.pid)
    assert team.svc.store.lifecycle.project_rows(team.pid)["edits"] == []
    team.svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/invoice.py", ["x"])
    clock.advance(hours=25)
    team.svc.views.status(team.pid)  # more than an hour later, so it runs again
    assert team.svc.store.lifecycle.project_rows(team.pid)["edits"] == []


def test_a_member_exports_their_own_data_and_an_admin_the_project(team):
    busy(team)
    mine = team.svc.privacy.export(team.m("sara"))
    assert mine["member"] == "sara"
    assert [e["path"] for e in mine["data"]["edits"]] == ["billing/invoice.py"]
    assert all(row["member_id"] == team.m("sara")["id"] for row in mine["data"]["intents"])
    with pytest.raises(PermissionDenied):
        team.svc.privacy.export(team.m("sara"), everything=True)
    everything = team.svc.privacy.export(team.m("aref"), everything=True)
    assert {m["name"] for m in everything["data"]["members"]} == {"aref", "sara", "mike"}
    assert "token_hash" not in everything["data"]["members"][0]


def test_forgetting_removes_activity_and_messages_and_frees_the_name(team):
    busy(team)
    result = team.svc.privacy.forget(team.m("sara"))
    new_name = result["now_shown_as"]
    assert new_name.startswith("forgotten-")
    rows = team.svc.store.lifecycle.project_rows(team.pid)
    sara_id = team.m("sara")["id"]
    for table in ("edits", "intents", "sessions", "claims", "warnings"):
        assert not [r for r in rows[table] if r.get("member_id") == sara_id], table
    assert not [n for n in rows["notifications"] if n["kind"] == "message"]  # her message to aref is gone
    assert not [e for e in rows["events"] if e["actor"] == "sara"]
    assert "sara" not in str(rows["events"])  # not even inside other events' text
    assert [d["member_id"] for d in rows["decisions"]] == [sara_id]  # the rule stays, credited to new_name
    assert {m["name"] for m in rows["members"]} == {"aref", new_name, "mike"}
    # her token is dead and the name can be used again
    assert team.svc.projects.join(team.pid, team.join_code, "sara")["member"]["name"] == "sara"


def test_only_admins_forget_others_and_the_last_admin_stays(team):
    with pytest.raises(PermissionDenied):
        team.svc.privacy.forget(team.m("sara"), "mike")
    assert team.svc.privacy.forget(team.m("aref"), "mike")["member"] == "mike"
    with pytest.raises(InvalidInput):
        team.svc.privacy.forget(team.m("aref"))


def test_export_and_forget_over_http(tmp_path):
    with TestClient(create_app(db_path=str(tmp_path / "p.db"), admin_token="adm")) as api:
        made = api.post("/api/v1/admin/projects", json={"name": "p", "admin_name": "aref"}, headers=_h("adm")).json()
        pid, aref = made["project"]["id"], made["admin_token"]
        sara = api.post("/api/v1/join", json={"project_id": pid, "join_code": made["join_code"], "name": "sara"})
        sara_token = sara.json()["token"]
        base = f"/api/v1/p/{pid}"
        assert api.get(f"{base}/export", headers=_h(sara_token)).json()["member"] == "sara"
        assert api.get(f"{base}/export?all=true", headers=_h(sara_token)).status_code == 403
        assert api.get(f"{base}/export?all=true", headers=_h(aref)).json()["member"] is None
        assert api.post(f"{base}/forget", json={}, headers=_h(sara_token)).status_code == 200
        assert api.get(f"{base}/export", headers=_h(sara_token)).status_code == 401  # the token died with it


def _h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
