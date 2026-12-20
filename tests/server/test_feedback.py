"""Feedback on warnings: each warning carries a reference, the person warned rates it, and the team sees
how often warnings were judged not useful."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ensemble.integrations.claude_code.render import format_notifications
from ensemble.server.app import create_app
from ensemble.server.errors import InvalidInput, NotFound


def warn_aref(team):
    team.svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/invoice.py", ["compute_tax"])
    return team.svc.activity.check(team.m("aref"), "billing/invoice.py", ["compute_tax"], team.s("aref"))


def test_a_warning_before_an_edit_carries_a_reference_to_rate_it(team):
    result = warn_aref(team)
    assert result["decision"] == "warn"
    ref = result["ref"]
    assert ref.startswith("w")
    assert f"Ensemble warning {ref}" in result["context"]
    assert "rate_warning" in result["context"]
    # the same warning, shown again in the same session, keeps its reference
    again = team.svc.activity.check(team.m("aref"), "billing/invoice.py", ["compute_tax"], team.s("aref"))
    assert again["ref"] == ref


def test_look_ahead_checks_and_allowed_edits_record_nothing(team):
    team.svc.activity.record_edit(team.m("sara"), team.s("sara"), "billing/invoice.py", ["compute_tax"])
    look = team.svc.activity.check(team.m("aref"), "billing/invoice.py", ["compute_tax"], team.s("aref"), notify=False)
    assert "ref" not in look
    free = team.svc.activity.check(team.m("aref"), "docs/readme.md", [], team.s("aref"))
    assert free["decision"] == "allow"
    assert "ref" not in free
    assert team.svc.feedback.summary(team.pid)["warnings"] == 0


def test_rating_counts_toward_the_team_summary(team):
    ref = warn_aref(team)["ref"]
    team.svc.feedback.rate(team.m("aref"), ref, False, "sara's change is in another function")
    summary = team.svc.feedback.summary(team.pid)
    assert (summary["warnings"], summary["rated"], summary["not_useful"]) == (1, 1, 1)
    assert summary["by_kind"] == [
        {"kind": "edit", "warnings": 1, "rated": 1, "not_useful": 1, "acted": 0, "collided": 0}
    ]
    assert summary["reasons"][0]["member"] == "aref"
    assert "another function" in summary["reasons"][0]["reason"]
    # rating again replaces the earlier answer
    team.svc.feedback.rate(team.m("aref"), ref.upper(), True)
    summary = team.svc.feedback.summary(team.pid)
    assert (summary["rated"], summary["not_useful"]) == (1, 0)
    assert any(e["type"] == "warning.rated" for e in team.svc.views.events(team.pid, 0, 500))


def test_only_the_person_warned_can_rate_a_warning(team):
    ref = warn_aref(team)["ref"]
    with pytest.raises(NotFound):
        team.svc.feedback.rate(team.m("mike"), ref, False)
    with pytest.raises(InvalidInput):
        team.svc.feedback.rate(team.m("aref"), "x12", False)
    with pytest.raises(NotFound):
        team.svc.feedback.rate(team.m("aref"), "w99999", False)


def test_warning_notifications_are_rated_by_their_id(team):
    svc = team.svc
    svc.intents.declare(team.m("sara"), title="Add VAT", scope=["billing/invoice.py"], session_id=team.s("sara"))
    svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py", ["render"])
    note = next(n for n in team.inbox("sara") if n["kind"] == "edit_impact")
    svc.feedback.rate(team.m("sara"), f"n{note['id']}", False, "render is not part of VAT")
    assert svc.feedback.summary(team.pid)["not_useful"] == 1
    mine = svc.feedback.recent(team.m("sara"))
    assert mine[0]["ref"] == f"n{note['id']}"
    assert mine[0]["useful"] is False
    # a message is not a warning
    svc.notifications.send_message(team.m("aref"), "sara", "hi")
    message = next(n for n in team.inbox("sara") if n["kind"] == "message")
    with pytest.raises(InvalidInput):
        svc.feedback.rate(team.m("sara"), f"n{message['id']}", False)


def test_a_warning_counts_as_acted_on_when_the_agent_reacts_to_it(team, clock):
    warn_aref(team)
    clock.advance(minutes=2)
    team.svc.notifications.send_message(team.m("aref"), "sara", "I'll wait for your compute_tax change")
    summary = team.svc.feedback.summary(team.pid)
    assert (summary["shown"], summary["acted"], summary["collided"]) == (1, 1, 0)
    assert summary["by_kind"][0]["acted"] == 1


def test_reactions_must_be_soon_and_to_the_right_person(team, clock):
    warn_aref(team)
    team.svc.notifications.send_message(team.m("aref"), "mike", "unrelated")  # not who the warning was about
    clock.advance(minutes=45)
    team.svc.notifications.send_message(team.m("aref"), "sara", "much later")  # too late to count
    assert team.svc.feedback.summary(team.pid)["acted"] == 0


def test_outcomes_from_events():
    from ensemble.server.services.feedback import Shown, outcome

    shown = Shown("edit", "aref", 1000.0, frozenset({"sara"}), "billing/invoice.py")

    def ev(type_, actor, at, **payload):
        return {"id": 1, "project_id": "p", "type": type_, "actor": actor, "payload": payload, "created_at": at}

    assert outcome(shown, [ev("intent.abandoned", "aref", 1100)]) == (True, False)
    assert outcome(shown, [ev("intent.abandoned", "sara", 1100)]) == (False, False)  # someone else's
    assert outcome(shown, [ev("message", "aref", 1100, to="all")]) == (True, False)
    assert outcome(shown, [ev("intent.updated", "aref", 900)]) == (False, False)  # before the warning
    merge = ev("merge.predicted", "sara", 5000, path="billing/invoice.py", members=["sara", "aref"])
    assert outcome(shown, [merge]) == (False, True)  # ignored, and then it really collided
    elsewhere = ev("merge.predicted", "sara", 5000, path="docs/x.md", members=["sara", "aref"])
    assert outcome(shown, [elsewhere]) == (False, False)


def test_agents_see_the_reference_next_to_warning_notifications():
    text = format_notifications(
        [
            {"id": 7, "kind": "intent_overlap", "severity": "high", "title": "Overlap with sara", "body": "x"},
            {"id": 8, "kind": "message", "severity": "info", "title": "Message from mike", "body": "hi"},
        ]
    )
    assert "Overlap with sara: x [n7]" in text
    assert "[n8]" not in text
    assert "rate_warning" in text
    plain = format_notifications([{"id": 8, "kind": "message", "severity": "info", "title": "Message", "body": "hi"}])
    assert "rate_warning" not in plain


def test_feedback_over_http(tmp_path):
    with TestClient(create_app(db_path=str(tmp_path / "f.db"), admin_token="adm")) as api:
        made = api.post("/api/v1/admin/projects", json={"name": "p", "admin_name": "aref"}, headers=_h("adm")).json()
        pid, aref = made["project"]["id"], made["admin_token"]
        sara = api.post(
            "/api/v1/join", json={"project_id": pid, "join_code": made["join_code"], "name": "sara"}
        ).json()["token"]
        base = f"/api/v1/p/{pid}"
        sessions = {
            name: api.post(f"{base}/sessions", json={"external_id": name}, headers=_h(tok)).json()["id"]
            for name, tok in (("aref", aref), ("sara", sara))
        }
        api.post(
            f"{base}/edits", json={"session_id": sessions["sara"], "path": "a.py", "symbols": ["f"]}, headers=_h(sara)
        )
        check = api.post(
            f"{base}/check", json={"session_id": sessions["aref"], "path": "a.py", "symbols": ["f"]}, headers=_h(aref)
        )
        ref = check.json()["ref"]
        rated = api.post(f"{base}/feedback", json={"ref": ref, "useful": False, "reason": "wrong"}, headers=_h(aref))
        assert rated.status_code == 200
        assert rated.json()["useful"] is False
        assert api.get(f"{base}/feedback", headers=_h(sara)).json()["not_useful"] == 1
        assert api.get(f"{base}/feedback/mine", headers=_h(aref)).json()[0]["ref"] == ref
        assert api.post(f"{base}/feedback", json={"ref": ref, "useful": True}, headers=_h(sara)).status_code == 404


def _h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
