"""Noise control: a member's mutes, and kinds of warning the team keeps rating not useful (auto-quiet)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ensemble.server.app import create_app
from ensemble.server.errors import InvalidInput, NotFound
from ensemble.server.services.noise import QUIET_MIN_RATINGS


def sara_edits(team, path="billing/invoice.py", symbol="compute_tax"):
    team.svc.activity.record_edit(team.m("sara"), team.s("sara"), path, [symbol])


def aref_checks(team, path="billing/invoice.py", symbol="compute_tax", who="aref"):
    return team.svc.activity.check(team.m(who), path, [symbol], team.s(who))


def test_a_muted_path_stops_the_warning_and_its_record(team):
    sara_edits(team)
    sara_edits(team, "docs/guide.md", "intro")
    team.svc.noise.mute(team.m("aref"), path="billing/**", minutes=60)
    quiet = aref_checks(team)
    assert quiet["decision"] == "allow"
    assert quiet["context"] == ""
    assert "ref" not in quiet  # nothing shown, nothing to rate
    assert aref_checks(team, "docs/guide.md", "intro")["decision"] == "warn"  # other paths still warn


def test_a_mute_about_one_teammate_leaves_the_others(team):
    sara_edits(team)
    team.svc.noise.mute(team.m("aref"), member="sara")
    assert aref_checks(team)["decision"] == "allow"
    team.svc.activity.record_edit(team.m("mike"), team.s("mike"), "billing/invoice.py", ["compute_tax"])
    shown = aref_checks(team)
    assert shown["decision"] == "warn"
    assert {c["member"] for c in shown["conflicts"]} == {"mike"}


def test_only_the_member_who_muted_is_affected(team):
    sara_edits(team)
    team.svc.noise.mute(team.m("aref"), path="billing/invoice.py")
    assert aref_checks(team)["decision"] == "allow"
    assert aref_checks(team, who="mike")["decision"] == "warn"


def test_a_refused_edit_is_never_muted(team):
    team.svc.claims.create(team.m("sara"), patterns=["billing/**"], mode="exclusive", session_id=team.s("sara"))
    team.svc.noise.mute(team.m("aref"), path="billing/**")
    team.svc.noise.mute(team.m("aref"), member="sara")
    refused = aref_checks(team)
    assert refused["decision"] == "deny"
    assert "blocked" in refused["context"]


def test_a_mute_ends_by_itself_and_can_be_removed(team, clock):
    sara_edits(team)
    made = team.svc.noise.mute(team.m("aref"), kind="edit", minutes=30)
    assert aref_checks(team)["decision"] == "allow"
    assert [m["id"] for m in team.svc.noise.mutes(team.m("aref"))] == [made["id"]]
    clock.advance(minutes=31)
    assert team.svc.noise.mutes(team.m("aref")) == []
    sara_edits(team)
    assert aref_checks(team)["decision"] == "warn"

    again = team.svc.noise.mute(team.m("aref"), kind="edit")
    with pytest.raises(NotFound):
        team.svc.noise.unmute(team.m("sara"), again["id"])  # not hers
    assert team.svc.noise.unmute(team.m("aref"), again["id"]) == 1
    back = aref_checks(team)
    assert back["conflicts"]  # unmuted: the conflict is back, and this session was shown it just now
    assert back["decision"] == "allow"
    assert back["repeat_of"]


def test_a_mute_must_say_what(team):
    with pytest.raises(InvalidInput):
        team.svc.noise.mute(team.m("aref"))
    with pytest.raises(InvalidInput):
        team.svc.noise.mute(team.m("aref"), kind="everything")
    with pytest.raises(NotFound):
        team.svc.noise.mute(team.m("aref"), member="nobody")
    with pytest.raises(InvalidInput):
        team.svc.noise.mute(team.m("aref"), kind="edit", minutes=60 * 24 * 365)


def test_muted_notifications_are_not_queued(team):
    svc = team.svc
    svc.intents.declare(team.m("sara"), title="Add VAT", scope=["billing/invoice.py"], session_id=team.s("sara"))
    svc.noise.mute(team.m("sara"), member="aref")
    svc.activity.record_edit(team.m("aref"), team.s("aref"), "billing/invoice.py", ["render"])
    assert [n for n in team.inbox("sara") if n["kind"] == "edit_impact"] == []
    svc.activity.record_edit(team.m("mike"), team.s("mike"), "billing/invoice.py", ["render"])
    assert [n["kind"] for n in team.inbox("sara")] == ["edit_impact"]  # from mike: not muted
    # messages are never muted
    svc.notifications.send_message(team.m("aref"), "sara", "hi")
    assert [n["kind"] for n in team.inbox("sara")] == ["edit_impact", "message"]


def _rate_intent_warnings(team, useful: bool, count: int = QUIET_MIN_RATINGS, start: int = 0) -> None:
    """*count* intent warnings for aref, on different files, each rated."""
    for i in range(start, start + count):
        path = f"pkg/mod{i}.py"
        team.svc.intents.declare(team.m("mike"), title=f"Rework mod{i}", scope=[path], session_id=team.s("mike"))
        shown = aref_checks(team, path, "")
        assert shown["conflicts"][0]["kind"] == "intent"
        team.svc.feedback.rate(team.m("aref"), shown["ref"], useful)


def test_a_kind_rated_not_useful_goes_quiet_for_low_and_medium_warnings(team):
    _rate_intent_warnings(team, useful=False)
    assert team.svc.noise.quiet_kinds(team.pid) == ["intent"]
    assert team.svc.feedback.summary(team.pid)["quiet"] == ["intent"]
    # sara's intent now overlaps quietly, for everyone
    team.svc.intents.declare(team.m("sara"), title="Add VAT", scope=["billing/**"], session_id=team.s("sara"))
    assert aref_checks(team, "billing/invoice.py", "")["decision"] == "allow"
    assert aref_checks(team, "billing/invoice.py", "", who="mike")["decision"] == "allow"
    # a high warning of another kind still shows: sara edited the very same function
    sara_edits(team)
    shown = aref_checks(team)
    assert shown["decision"] == "warn"
    assert [c["kind"] for c in shown["conflicts"]] == ["edit"]


def test_auto_quiet_needs_enough_ratings(team):
    _rate_intent_warnings(team, useful=False, count=QUIET_MIN_RATINGS - 1)
    assert team.svc.noise.quiet_kinds(team.pid) == []  # too few ratings to judge


def test_auto_quiet_needs_mostly_negative_ratings_and_can_be_turned_off(team):
    _rate_intent_warnings(team, useful=True, count=6)
    _rate_intent_warnings(team, useful=False, count=4, start=10)
    assert team.svc.noise.quiet_kinds(team.pid) == []  # 4 of 10 not useful: under the bar
    _rate_intent_warnings(team, useful=False, count=5, start=20)
    assert team.svc.noise.quiet_kinds(team.pid) == ["intent"]  # 9 of 15
    team.svc.projects.update_settings(team.m("aref"), {"auto_quiet": False})
    assert team.svc.noise.quiet_kinds(team.pid) == []
    with pytest.raises(InvalidInput):
        team.svc.projects.update_settings(team.m("aref"), {"auto_quiet": "maybe"})


def test_old_ratings_stop_counting(team, clock):
    _rate_intent_warnings(team, useful=False)
    clock.advance(hours=24 * 15)
    assert team.svc.noise.quiet_kinds(team.pid) == []


def test_mutes_over_http(tmp_path):
    with TestClient(create_app(db_path=str(tmp_path / "m.db"), admin_token="adm")) as api:
        made = api.post("/api/v1/admin/projects", json={"name": "p", "admin_name": "aref"}, headers=_h("adm")).json()
        pid, aref = made["project"]["id"], made["admin_token"]
        base = f"/api/v1/p/{pid}"
        created = api.post(f"{base}/mutes", json={"path": "docs/**", "minutes": 120}, headers=_h(aref))
        assert created.status_code == 200
        mute_id = created.json()["id"]
        assert [m["path"] for m in api.get(f"{base}/mutes", headers=_h(aref)).json()] == ["docs/**"]
        assert api.post(f"{base}/mutes", json={}, headers=_h(aref)).status_code == 422  # says nothing to mute
        assert api.post(f"{base}/mutes", json={"kind": "edit", "minutes": 0}, headers=_h(aref)).status_code == 422
        assert api.delete(f"{base}/mutes/{mute_id}", headers=_h(aref)).json() == {"removed": 1}
        assert api.delete(f"{base}/mutes/{mute_id}", headers=_h(aref)).status_code == 404
        api.post(f"{base}/mutes", json={"kind": "merge"}, headers=_h(aref))
        assert api.delete(f"{base}/mutes", headers=_h(aref)).json() == {"removed": 1}
        assert (
            api.patch(f"{base}/settings", json={"auto_quiet": False}, headers=_h(aref)).json()["settings"]["auto_quiet"]
            is False
        )


def _h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
